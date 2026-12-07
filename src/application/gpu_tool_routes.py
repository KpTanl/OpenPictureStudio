from collections import OrderedDict
from contextlib import contextmanager
import json
import logging
from pathlib import Path
from threading import RLock, Condition, Lock
from concurrent.futures import CancelledError

from ..core.contracts.gpu import DeviceModelSpec, GpuExecutionError
from ..core.contracts.execution import current_execution
from ..core.beauty_detection import DETECTION_SPECS
from ..core.contracts.beauty import detail_beauty_algorithm, DETAIL_BEAUTY_PROFILES
from .shared_stages import SharedStageStore

logger = logging.getLogger(__name__)


class _Route:
    def __init__(self, owner, identity, reference, definition, inference, resources, models, dependencies, neutral, layouts):
        self.owner, self.identity, self.reference, self.definition = owner, identity, reference, definition
        self.inference, self.resources, self.models = inference, resources, models
        self.dependencies, self.neutral = dependencies, neutral
        self.layouts = layouts
        self.runtime = inference.device_runtime_identity() if resources and not neutral and reference.tool_id != "beauty" else ()
        # held：这次借用里拿过的共用会话（键 → 角色），借用结束时清空
        self.held, self.face, self.users = {}, None, 0
        self.retiring = False
        self.lock = RLock()
        self.passed = set()

    @property
    def required(self):
        if self.reference.tool_id == "beauty":
            from .gpu_beauty import COLOR_KEYS, WARP_KEYS
            return frozenset((*COLOR_KEYS, *WARP_KEYS, "combined", "multiple", "alpha", "crop", "no_face"))
        if self.reference.tool_id == "denoise":
            methods = ("ai", "tiles", "small", "tail") if self.resources else ("bilateral", "gaussian", "median")
            return frozenset((*methods, "luma", "chroma", "sharpen", "combined", "alpha", "edge"))
        if self.reference.tool_id == "bg_remove":
            return frozenset(("ai" if self.resources else "color", "edge", "transparent", "white", "black", "alpha"))
        if self.reference.tool_id == "id_photo":
            return frozenset(("crop", "single", "sheet", "alpha", "background", "ai" if self.resources else "preserve"))
        extra = ("contain", "cover", "pad", "2x", "4x", "4k") if "super_resolution" in self.models else ()
        return frozenset(("tiles", "alpha", "transparent", "all_transparent", "layout", "chain", *self.models, *extra))

    @property
    def key(self):
        """验收记录里这条路线的键：工具实现、模型文件的 SHA-256，以及两个运行库文件的修改时间和大小。"""
        reference = self.reference
        return json.dumps([reference.tool_id, reference.params_version, reference.implementation_id,
                           reference.implementation_version, sorted(reference.resources),
                           [item[1:] for item in self.runtime[-1]] if self.runtime else []])

    @property
    def capable(self):
        if self.reference.tool_id == "denoise" and not self.resources:
            return self.neutral or self.reference.implementation_version == "3" and self.owner.backend._denoise_ready
        return self.neutral or self.reference.tool_id == "beauty" or self.required <= self.passed

    def face_session(self, cancelled):
        with self.lock:
            if self.face is None:
                algorithm = detail_beauty_algorithm(self.reference.implementation_version)
                version = DETAIL_BEAUTY_PROFILES[algorithm][2]
                spec = DETECTION_SPECS[version if "face_locator" in self.resources else min(version, 2)]
                self.face = self.inference.create_face_session(self.resources["face_model"], detection_spec=spec,
                    locator_path=self.resources.get("face_locator"), cancelled=cancelled)
            return self.face

    def model(self, role, cancelled, spec=None):
        if spec is None:
            model = self.models[role]
            size = model.tile, model.tile
            spec = DeviceModelSpec(size, (model.tile*model.scale,)*2, source_colorspace="srgb", destination_colorspace="srgb")
        return self.owner.session(self, role, spec, cancelled)

    def needs(self, params):
        """这一步要用的模型：[(角色, 输入尺寸)]。"""
        checked = self.definition.parameters.normalize(params, self.reference.params_version)
        if self.neutral or not self.resources or not checked.success:
            return []
        params, tool = checked.data, self.reference.tool_id
        if tool == "ai_enhance":
            from ..core.tools.enhancement import required_models
            roles = {role for role, _ in required_models(params)}
            return [(role, (model.tile, model.tile)) for role, model in self.models.items() if role in roles]
        if tool == "denoise":
            if params["method"] != "ai" or not (params["strength"] or params["color_strength"]):
                return []
            from .gpu_denoise import GpuDenoise
            layout = self.layouts["denoise_model"]
            tile = GpuDenoise.tile_spec(layout)[0]
            return [("denoise_model", (layout[0][3] or tile, layout[0][2] or tile))]
        if tool in ("bg_remove", "id_photo"):
            return [("model", (320, 320))]
        return []

    def execute(self, source, params, context, cancelled, snapshot=None):
        if self.neutral:
            return source
        if self.reference.tool_id == "ai_enhance":
            from .gpu_enhancement import GpuEnhancement
            return GpuEnhancement(self.owner.backend, self.models, lambda role: self.model(role, cancelled), cancelled).execute(source, params)
        if self.reference.tool_id == "denoise":
            from .gpu_denoise import GpuDenoise
            version = int(self.reference.implementation_version) if self.reference.implementation_id == "denoise.basic" else 2
            return GpuDenoise(self.owner.backend, lambda role, spec: self.model(role, cancelled, spec),
                self.layouts.get("denoise_model"), cancelled).execute(source, params, version)
        if self.reference.tool_id in ("bg_remove", "id_photo"):
            from .gpu_segmentation import GpuSegmentation
            processor = GpuSegmentation(self.owner.backend, lambda role, spec: self.model(role, cancelled, spec),
                                        self.layouts.get("model"), cancelled)
            return (processor.background if self.reference.tool_id == "bg_remove" else processor.photo)(source, params)
        from .gpu_beauty import GpuBeauty
        from .gpu_faces import upload_face_snapshot
        prepared = snapshot if snapshot is not None else context.get("prepared_input")
        snapshot = upload_face_snapshot(self.owner.backend, source, prepared, cancelled)
        return GpuBeauty(self.owner.backend, cancelled).execute(source, params, snapshot, node_id=context.get("node_id", ""))

    def close(self):
        with self.lock:
            face, self.face = self.face, None
        if face is not None:
            face.close()


class GpuToolRoutes:
    def __init__(self, backend):
        self.backend, self.lock = backend, RLock()
        self.condition = Condition(self.lock)
        self.routes = OrderedDict()
        self.metadata = OrderedDict()
        # 模型会话按（模型文件, 规格, 运行环境）共用：参数不同的几条路线用同一个模型时只建一份，按最近使用排。
        # 建会话要等显卡，所以不在 lock 里建；creating 让会话一次只建一个，同一个模型不会建出两份
        self.sessions = OrderedDict()
        self.creating = Lock()
        # 排进后台、还没验完的路线
        self.accepting = set()

    def _file(self, route, role):
        return self.backend._path(str(Path(route.resources[role]).resolve())), route.runtime

    def _key(self, route, role, spec):
        return *self._file(route, role), spec

    @staticmethod
    def _short(key):
        """共用会话的键去掉规格、只留输入尺寸，估算时用。"""
        return key[:2], tuple(key[2].input_size)

    def _busy(self):
        return {key for route in self.routes.values() if route.users for key in route.held}

    def session(self, route, role, spec, cancelled):
        key = self._key(route, role, spec)
        with self.creating:
            with self.lock:
                execution = current_execution.get()
                serial = execution is not None and execution.selection_reason == "gpu_stage_serial"
                done = [item for item, used in route.held.items() if used != role] if (serial or route.users == 1) else []
                for item in done:
                    route.held.pop(item)
                route.held[key] = role
                session = self.sessions.get(key)
                if session is not None:
                    self.sessions.move_to_end(key)
            # 准入判定这一步同一时间只容得下一个模型：模型按顺序各跑完整幅图，前面的已经用完，先放掉
            if serial:
                self._close(done)
            if session is not None:
                return session
            try:
                session = route.inference.create_device_session(route.resources[role], spec, cancelled=cancelled)
            except GpuExecutionError as reason:
                with self.lock:
                    done = [item for item, used in route.held.items() if used != role]
                    for item in done:
                        route.held.pop(item)
                if reason.code != "memory_pressure" or not done:
                    raise
                # 整条链放不下：模型按顺序各跑完整幅图，前面的已经用完，放掉它们的会话再建
                self._close(done)
                session = route.inference.create_device_session(route.resources[role], spec, cancelled=cancelled)
            with self.lock:
                self.sessions[key] = session
            return session

    def _close(self, keys):
        with self.lock:
            busy = self._busy()
            sessions = [self.sessions.pop(key) for key in keys if key in self.sessions and key not in busy]
        for session in sessions:
            session.close()
        return bool(sessions)

    @staticmethod
    def supported(reference):
        if reference.tool_id == "denoise":
            return reference.params_version == 2 and (reference.implementation_id == "denoise.basic" and reference.implementation_version in ("2", "3")
                or reference.implementation_id == "denoise.ai" and reference.implementation_version == "2")
        if reference.tool_id == "id_photo":
            return reference.params_version == 2 and reference.implementation_id == "id_photo.managed" and reference.implementation_version == "1"
        if reference.params_version != 3:
            return False
        if reference.tool_id == "bg_remove":
            return reference.implementation_id == "bg_remove.managed" and reference.implementation_version == "1"
        if reference.tool_id == "ai_enhance":
            return reference.implementation_id == "ai_enhance.neural" and reference.implementation_version == "1"
        if reference.tool_id == "beauty" and reference.implementation_id == "beauty.detail":
            try:
                return detail_beauty_algorithm(reference.implementation_version) == 5
            except ValueError:
                pass
        return False

    @staticmethod
    def contract(reference):
        from ..core.tools.managed_models import MANAGED_BEAUTY_PARAMETERS, MANAGED_BG_PARAMETERS
        from ..core.tools.enhancement import ENHANCE_PARAMETERS
        from ..core.tools.denoise import DENOISE_PARAMETERS
        from ..core.tools.id_photo import MANAGED_ID_PHOTO_PARAMETERS
        return {"beauty": MANAGED_BEAUTY_PARAMETERS, "ai_enhance": ENHANCE_PARAMETERS,
                "denoise": DENOISE_PARAMETERS, "bg_remove": MANAGED_BG_PARAMETERS,
                "id_photo": MANAGED_ID_PHOTO_PARAMETERS}[reference.tool_id]

    def bind(self, reference, params, definition, paths, models, inference, dependencies):
        if not self.supported(reference) or self.backend.snapshot().state != "ready":
            return None
        neutral = definition.parameters.is_neutral(params, reference.params_version)
        if paths and not neutral and reference.tool_id != "beauty" and not (
                inference.device_models_enabled(planning=True) and inference.device_runtime_ready()):
            return None
        descriptors = {}
        if reference.tool_id == "ai_enhance":
            for role, digest in reference.resources:
                found = models.resolve_digest(digest) if models is not None else None
                if found is None:
                    return None
                descriptor = models.snapshot(found[0]).descriptor
                if descriptor.adapter != "rgb_restoration":
                    return None
                descriptors[role] = descriptor
        layouts = {}
        if reference.tool_id in ("denoise", "bg_remove", "id_photo") and paths:
            from .model_tensor_metadata import tensor_metadata
            try:
                for role, path in paths.items():
                    key = self.backend._path(path)
                    with self.lock:
                        layout = self.metadata.get(key)
                    if layout is None:
                        layout = tensor_metadata(path)
                    with self.lock:
                        self.metadata[key] = layout
                        self.metadata.move_to_end(key)
                        while len(self.metadata) > 32:
                            self.metadata.popitem(last=False)
                    layouts[role] = layout
            except (OSError, ValueError):
                return None
        runtime = inference.device_runtime_identity() if paths and not neutral and reference.tool_id != "beauty" else ()
        files = tuple(sorted((role, self.backend._path(str(Path(path).resolve()))) for role, path in paths.items()))
        identity = SharedStageStore.key("gpu.tool.route", (reference, files, tuple(sorted(descriptors.items())),
            tuple(sorted(layouts.items())), runtime, self.backend.snapshot().identity, neutral,
            "cpu-face-snapshot-v1" if reference.tool_id == "beauty" else "device-model-v1"))[-1]
        deps = (*dependencies, ("gpu_route", identity))
        with self.lock:
            created = identity not in self.routes
            if created:
                self.routes[identity] = _Route(self, identity, reference, definition, inference, dict(paths),
                                               descriptors, deps, neutral, layouts)
            added = self.routes[identity]
            self.routes.move_to_end(identity)
            for key in tuple(self.routes):
                route = self.routes[key]
                if len(self.routes) <= 64:
                    break
                if key != identity and not route.users and not route.retiring and route.face is None:
                    self.routes.pop(key)
        if created and added.runtime:
            self._review(added, params)
        return identity

    def stored(self):
        """这块显卡、驱动与版本上存盘的路线验收记录：{路线键: 记录}。"""
        from .gpu_qualification import stored_routes
        return stored_routes(self.backend._qualification_key)

    def _review(self, route, params):
        """新建的模型路线先查验收记录：通过的直接开放，结果不一致的保持 CPU，没有记录的排进后台验收。"""
        record = self.stored().get(route.key)
        if record is None:
            with self.lock:
                self.accepting.add(route.identity)
            self.backend._submit(self._accept, route.identity, dict(params))
        elif record.get("passed") is True:
            route.passed.update(route.required)

    def _accept(self, identity, params):
        try:
            self._run_acceptance(identity, params)
        finally:
            with self.lock:
                self.accepting.discard(identity)

    def _run_acceptance(self, identity, params):
        """在 GPU 后台线程上按最低优先级验收一条路线。显存不够、出错或中途取消都不写记录，下次启动再验。"""
        from .gpu_route_acceptance import accept
        from .gpu_qualification import store_route
        device = self.backend.snapshot().identity
        with self.lock:
            route = self.routes.get(identity)
        if route is None or route.capable:
            return
        cancelled = lambda: (self.backend._closed or self.backend._status.identity != device
                             or self.routes.get(identity) is not route)
        cancelled.priority = 2
        try:
            record = accept(self, route, params, cancelled)
        except CancelledError:
            return
        except Exception as error:
            logger.info("GPU 工具路线验收未完成 tool=%s reason=%r", route.reference.tool_id, error)
            return
        store_route(self.backend._qualification_key, route.key, record)
        logger.info("GPU 工具路线验收 tool=%s record=%s", route.reference.tool_id, record)

    def supports(self, implementation, dependencies):
        identity = next((item[1] for item in dependencies if item[0] == "gpu_route"), None)
        with self.lock:
            route = self.routes.get(identity)
            return bool(route is not None and route.capable and route.dependencies == dependencies
                and implementation == (route.reference.tool_id, route.reference.params_version,
                    route.reference.implementation_id, route.reference.implementation_version)
                and (route.reference.tool_id == "beauty" or not route.resources or route.neutral or route.inference.device_models_enabled(planning=True)))

    def pending(self):
        with self.lock:
            return tuple({"identity": identity, "reference": route.reference, "resources": dict(route.resources),
                "required": tuple(sorted(route.required)), "passed": tuple(sorted(route.passed)), "ready": route.capable,
                "accepting": identity in self.accepting} for identity, route in self.routes.items())

    def hint(self, reference, params):
        with self.lock:
            routes = tuple(self.routes.values())
        return any(route.reference == reference and route.capable
            and route.definition.parameters.is_neutral(params, reference.params_version) == route.neutral
            and (route.reference.tool_id == "beauty" or not route.resources or route.neutral or route.runtime == route.inference.device_runtime_identity()
                 and route.inference.device_models_enabled()) for route in routes)

    def evictable_bytes(self, keep=()):
        """可释放的闲置模型会话占用的显存估算，不释放会话。"""
        with self.lock:
            busy = self._busy()
            return sum(session._budget_bytes for key, session in self.sessions.items()
                       if key not in busy and self._short(key) not in keep)

    def estimate(self, requirements, graph, steps):
        """(图像要用的显存峰值, 耗时系数, 要新建的模型会话共占多少, 这一步用的模型里最大的一个, 这一步要留着的路线和会话)。
        模型会话按实测占用算（GpuBackend.model_footprint）；已经建好的在进程占用里，不重复算。"""
        peak, cost, models, largest, keep = 0, 0, 0, 0, set()
        with self.lock:
            routes = {identity: route for identity, route in self.routes.items()}
            resident = {self._short(key) for key in self.sessions}
        for item in requirements:
            identity = next((value[1] for value in item.dependencies if value[0] == "gpu_route"), None)
            route = routes.get(identity)
            if route is None or route.neutral:
                continue
            keep.add(identity)
            params = graph.node(item.node_id).params["settings"]
            for role, model_size in route.needs(params):
                short = self._file(route, role), model_size
                footprint = self.backend.model_footprint(route.resources[role], model_size)
                largest = max(largest, footprint)
                if short not in resident and short not in keep:
                    models += footprint
                keep.add(short)
            size, output_size = steps[item.node_id]
            incoming = size[0]*size[1]
            outgoing = output_size[0]*output_size[1]
            if route.reference.tool_id == "beauty":
                peak = max(peak, incoming*48 + min(incoming, 4_000_000)*768)
                cost += 80
            elif route.reference.tool_id == "denoise":
                peak = max(peak, incoming*192)
                cost += 48
            elif route.reference.tool_id in ("bg_remove", "id_photo"):
                peak = max(peak, max(incoming, outgoing)*160)
                cost += 40 if route.resources else 8
            else:
                from ..core.tools.enhancement import output_plan, _upscales, _final_plan, _banded
                model = route.models.get("super_resolution")
                working = max(incoming, outgoing)*160
                if model is not None and _upscales(output_plan(size, params)):
                    full_size = size[0]*model.scale, size[1]*model.scale
                    final = _final_plan(full_size, output_plan(size, params), params)
                    if _banded(full_size, final):
                        band = min(size[1], model.tile-2*model.overlap)*model.scale*full_size[0]
                        working = incoming*96+outgoing*48+band*128
                    else:
                        working = incoming*64+full_size[0]*full_size[1]*96+outgoing*48
                peak = max(peak, working)
                cost += 40*len(route.models)
        return peak, cost, models, largest, keep

    def invalidate(self, face_identity=None):
        with self.lock:
            for route in self.routes.values():
                if face_identity is None or route.face is not None and route.face.identity == face_identity:
                    route.passed.clear()

    @contextmanager
    def borrow(self, identity, cancelled=lambda: False):
        with self.condition:
            route = self.routes.get(identity)
            if route is None:
                raise GpuExecutionError("device_changed", "GPU tool route belongs to a retired device")
            while route.retiring:
                if cancelled():
                    raise CancelledError()
                self.condition.wait(.05)
            if self.routes.get(identity) is not route:
                raise GpuExecutionError("device_changed", "GPU tool route belongs to a retired device")
            route.users += 1
            self.routes.move_to_end(identity)
        try:
            yield route
        finally:
            with self.condition:
                route.users -= 1
                if not route.users:
                    route.held.clear()
                self.condition.notify_all()

    def _close_idle(self, route):
        with self.condition:
            if route.users or route.retiring:
                return
            route.retiring = True
        try:
            route.close()
        finally:
            with self.condition:
                route.retiring = False
                self.condition.notify_all()

    def trim_models(self):
        with self.condition:
            idle = [route for route in self.routes.values() if not route.users and route.face is not None]
            keys = tuple(self.sessions)
        self._close(keys)
        for route in idle:
            self._close_idle(route)

    def make_room(self, enough, keep=()):
        """从最久没用的放起，放掉闲着的模型会话，直到 enough() 为真；keep 里的路线和会话（见 estimate）不放。"""
        while not enough():
            with self.condition:
                busy = self._busy()
                key = next((key for key in self.sessions if key not in busy and self._short(key) not in keep), None)
                route = None if key is not None else next((item for identity, item in self.routes.items()
                    if identity not in keep and not item.users and not item.retiring and item.face is not None), None)
            if key is not None:
                self._close((key,))
            elif route is not None:
                self._close_idle(route)
            else:
                return

    @contextmanager
    def face_session(self, identity, cancelled=lambda: False):
        with self.borrow(identity, cancelled) as route:
            yield route.face_session(cancelled)

    def execute(self, reference, source, params, context, cancelled):
        execution = current_execution.get()
        requirement = next((item for item in execution.requirements if item.node_id == context["node_id"]), None)
        if requirement is None or not self.supports(requirement.implementation, requirement.dependencies):
            raise GpuExecutionError("chain_capability_missing", "GPU tool route is unavailable")
        identity = next(item[1] for item in requirement.dependencies if item[0] == "gpu_route")
        with self.borrow(identity, cancelled) as route:
            if route.reference != reference:
                raise GpuExecutionError("model_identity", "GPU tool resources changed")
            return route.execute(source, params, context, cancelled)

    def qualify(self, identity, source, params, expected, case, cancelled=lambda: False, *, snapshot=None, node_id=""):
        from ..core.photo_engine import display_rgba8
        import numpy as np
        if current_execution.get() is not None:
            raise ValueError("GPU 工具验收需要独立调用")
        single = isinstance(case, str)
        cases = (case,) if single else tuple(case)
        with self.borrow(identity, cancelled) as route:
            if not cases or any(item not in route.required for item in cases):
                route.passed.clear()
                raise ValueError("GPU 工具验收场景无效")
            checked = route.definition.parameters.normalize(params, route.reference.params_version)
            if not checked.success or source.gpu_image is None or source.is_proxy:
                route.passed.clear()
                raise ValueError("GPU 工具验收输入无效")
            if not source.content_identity or source.content_identity != expected.content_identity or expected.backend_identity[0] != "cpu":
                route.passed.clear()
                raise ValueError("GPU 工具对照输入身份无效")
            try:
                context = {"node_id": node_id, "is_cancelled": cancelled,
                    "upstream_identity": (source.content_identity, source.gpu_image.resident.identity)}
                with self.backend.frame(source.gpu_image.backend_identity, cancelled):
                    result = route.execute(source, checked.data, context, cancelled, snapshot=snapshot)
                actual = result.materialize(cancelled)
                expected = expected.materialize(cancelled)
                passed = (actual.orig_size == expected.orig_size and actual.pixels.shape == expected.pixels.shape
                    and (actual.alpha is None) == (expected.alpha is None) and actual.effect_status == expected.effect_status)
                maximum, share = 0, 0.0
                passed = passed and source.backend_identity == self.backend.snapshot().identity
                passed = passed and (route.reference.tool_id == "beauty" or not route.resources or route.runtime == route.inference.device_runtime_identity())
                if passed:
                    first, second = display_rgba8(actual), display_rgba8(expected)
                    difference = np.abs(first.astype(np.int16)-second.astype(np.int16))
                    # 两边都完全透明的像素看不见颜色，只比透明度：缩放后透明度只差 1e-7 量级时，一边会除回颜色、一边置零
                    difference[(first[..., 3] == 0) & (second[..., 3] == 0), :3] = 0
                    maximum, share = int(np.max(difference)), float(np.mean(np.any(difference > 1, axis=-1)))
                    # 用模型的路线：8 位最大误差 ≤4、误差超过 1 的像素 ≤0.1%；其余 ≤1
                    limit, spread = (4, .001) if route.runtime else (1, 0)
                    passed = (maximum <= limit and share <= spread and np.isfinite(actual.pixels).all()
                              and (actual.alpha is None or np.isfinite(actual.alpha).all()))
                    passed = passed and (actual.colorspace, actual.white_point, actual.gamut, actual.color_pipeline) == (
                        expected.colorspace, expected.white_point, expected.gamut, expected.color_pipeline)
                source_alpha = source_pixels = None
                enhance_meta = None
                failed_case = cases[0]
                if passed:
                    for item in cases:
                        if item == "multiple":
                            passed = bool(actual.effect_status and actual.effect_status[-1].processed >= 2)
                        if item == "alpha" or route.reference.tool_id == "ai_enhance" and item in ("transparent", "all_transparent"):
                            if source_alpha is None:
                                source_alpha = source.materialize(cancelled).alpha
                            if source_alpha is None:
                                passed = False
                            elif item == "alpha":
                                passed = passed and bool(np.any((source_alpha > 0) & (source_alpha < 1)))
                            elif item == "transparent":
                                passed = passed and bool(np.any(source_alpha <= 1e-6) and np.any(source_alpha > 1e-6))
                            else:
                                passed = passed and bool(np.all(source_alpha <= 1e-6))
                        if route.reference.tool_id == "beauty":
                            if item in checked.data and not checked.data[item]:
                                passed = False
                            if item == "combined":
                                from .gpu_beauty import COLOR_KEYS, WARP_KEYS
                                passed = passed and all(checked.data[key] for key in (*COLOR_KEYS, *WARP_KEYS))
                            if item == "no_face":
                                passed = passed and bool(actual.effect_status and actual.effect_status[-1].status == "no_face")
                            elif not actual.effect_status or actual.effect_status[-1].processed < 1:
                                passed = False
                        elif route.reference.tool_id == "ai_enhance":
                            if enhance_meta is None:
                                from ..core.tools.enhancement import enhancement_required_resources, output_plan, _upscales
                                settings = checked.data
                                plan = output_plan(source.orig_size, settings)
                                active = {entry.role for entry in enhancement_required_resources(settings)}
                                enhance_meta = (settings, plan, active, _upscales)
                            settings, plan, active, _upscales = enhance_meta
                            if item in route.models:
                                passed = passed and item in active and (item != "super_resolution" or _upscales(plan))
                            elif item == "chain":
                                passed = passed and set(route.models) <= active
                            elif item == "tiles":
                                step = min(model.tile-2*model.overlap for model in route.models.values())
                                passed = passed and max(source.orig_size) > step
                            elif item in ("2x", "4x", "4k"):
                                passed = passed and settings["target"] == item
                            elif item in ("contain", "cover", "pad"):
                                passed = passed and settings["fit"] == item
                                if item == "pad":
                                    passed = passed and any(plan.padding)
                                elif item == "cover":
                                    passed = passed and plan.crop_box is not None and plan.crop_box != (0, 0, *source.orig_size)
                        elif route.reference.tool_id == "denoise":
                            settings = checked.data
                            filtering = bool(settings["strength"] or settings["color_strength"])
                            if item in ("bilateral", "gaussian", "median", "ai"):
                                passed = passed and settings["method"] == item and bool(settings["strength"] or settings["color_strength"])
                            elif item in ("luma", "chroma", "sharpen"):
                                passed = passed and bool(settings[{"luma": "strength", "chroma": "color_strength", "sharpen": "sharpen"}[item]])
                            elif item == "combined":
                                passed = passed and all(settings[key] for key in ("strength", "color_strength", "sharpen"))
                            elif item in ("tiles", "small", "tail"):
                                from .gpu_denoise import GpuDenoise
                                tile, _, stride = GpuDenoise.tile_spec(route.layouts["denoise_model"])
                                width, height = source.pixels.shape[1::-1]
                                tiled = max(width, height) > tile
                                tail = any(length-start < tile for length in (width, height) for start in range(0, length, stride))
                                passed = passed and settings["method"] == "ai" and filtering
                                passed = passed and (not tiled if item == "small" else tiled and (item != "tail" or tail))
                            elif item == "edge":
                                if source_pixels is None:
                                    source_pixels = source.materialize(cancelled).pixels
                                border = np.concatenate((source_pixels[0], source_pixels[-1], source_pixels[:, 0], source_pixels[:, -1]))
                                passed = passed and bool(filtering or settings["sharpen"]) and bool(np.ptp(border, axis=0).max() > .01)
                        elif route.reference.tool_id == "bg_remove":
                            settings = checked.data
                            if item in ("ai", "color"):
                                passed = passed and settings["mode"] == item
                            elif item in ("transparent", "white", "black"):
                                passed = passed and settings["bg_type"] == item
                            elif item == "edge":
                                passed = passed and settings["edge_radius"] > 0
                        elif route.reference.tool_id == "id_photo":
                            settings = checked.data
                            if item in ("single", "sheet"):
                                passed = passed and settings["layout"] == ("single" if item == "single" else "sheet_6inch")
                            elif item == "crop":
                                passed = passed and settings["crop_rect"] is not None and tuple(settings["crop_rect"]) != (0, 0, 1, 1)
                            elif item == "background":
                                passed = passed and settings["background"] is not None
                            elif item == "ai":
                                passed = passed and settings["ai_matting"] and settings["background"] is not None
                            elif item == "preserve":
                                passed = passed and settings["background"] is None
                        if not passed:
                            failed_case = item
                            break
                if passed:
                    route.passed.update(cases)
                else:
                    route.passed.clear()
                return {"passed": bool(passed), "case": case if single else (cases if passed else failed_case),
                        "max_lsb": maximum, "share": share, "identity": identity, "ready": route.capable, "actual": actual}
            except BaseException:
                route.passed.clear()
                raise

    def clear(self):
        with self.condition:
            routes, self.routes = tuple(self.routes.values()), OrderedDict()
            self.metadata.clear()
            self.accepting.clear()
            self.condition.notify_all()
            while any(route.users or route.retiring for route in routes):
                self.condition.wait(.05)
            sessions, self.sessions = tuple(self.sessions.values()), OrderedDict()
        for route in routes:
            route.close()
        for session in sessions:
            session.close()
