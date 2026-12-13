from dataclasses import replace
import json
import logging
import os
import tempfile
from threading import Lock
import numpy as np

from ..core.contracts.gpu import DevicePixels, GpuArtifact, GpuResident
from ..core.contracts.tools import ToolReference
from ..core.photo_engine import RenderSource, display_rgba8
from ..core.tools.geometry import execute_crop, execute_shape, execute_lasso, CROP_PARAMETERS, SHAPE_PARAMETERS, LASSO_PARAMETERS
from .gpu_geometry import GpuGeometry

logger = logging.getLogger(__name__)


class _Qualification:
    def __init__(self, device, cancelled):
        self.device, self.cancelled = device, cancelled

    def operate(self, artifact, name, identity, size, operation, cancelled, **kwargs):
        return GpuArtifact(GpuResident(operation(self.device, cancelled), artifact.backend_identity,
                           identity=(artifact.resident.identity, name, identity)),
                           self, artifact.family, artifact.source_path)

    @staticmethod
    def resolve(artifact, cancelled):
        return artifact

    def lut(self, artifact, digest, assets, cancelled):
        from ..core.filters.lut import gpu_layout
        from ..core.tools.filter import ASSET_TYPE
        carrier = self.device.upload_packed(gpu_layout(assets.store(ASSET_TYPE).load(digest, cancelled)), cancelled)
        return GpuArtifact(GpuResident(carrier, artifact.backend_identity, identity=("lut", digest)),
                           self, artifact.family, artifact.source_path)

    @staticmethod
    def strip_frame():
        return None


def qualify_color(device, compute, cancelled):
    from uuid import UUID
    from ..core.photo_engine import render_source
    from ..core.tools.color import color_engine_contract
    from .gpu_color import GpuColor
    y, x = np.mgrid[:41, :47]
    with compute.borrow(cancelled, priority=2, threads=1):
        pixels = np.stack(((x % 19)/18, (y % 17)/16, ((x*7+y*11)%37)/36), axis=-1).astype(np.float32)
        pixels[0, :3] = ((0, 0, 0), (2.5, .03, -.1), (.0003, .0008, .004))
        alpha = ((x+y)%13).astype(np.float32)/12
        source = RenderSource(pixels, alpha, "linear32", "qualification", False, (47, 41), "srgb-direct")
        cases = []
        for version in (1, 2, 3, 4):
            base = {"process_version": version, "look": "ops_v2" if version == 4 else "opv_v2", "temperature": 19, "tint": -13,
                "exposure": 1.27, "brightness": 1.17, "contrast": 1.16, "saturation": 1.11,
                "vibrance": 33, "shadows": 28, "highlights": -41, "whites": 17, "blacks": -9,
                "texture": 21, "clarity": -16, "dehaze": 25, "sharpness": 1.02,
                "curves": {"rgb": [[0, 0], [53, 41], [180, 197], [255, 255]], "g": [[0, 0], [127, 142], [255, 255]]},
                "color_mixer": {"orange": {"hue": -13, "sat": 21, "lum": -17}, "blue": {"hue": 11, "sat": -19}}}
            cases.append(base)
            local = {"id": str(UUID(int=1)), "name": "1", "enabled": True, "type": "radial",
                "center": [.43, .57], "radius": [.37, .23], "angle": 23, "feather": .57,
                "params": {"exposure": -.73, "shadows": 29, "saturation": .21}}
            if version == 4:
                shape = {key: value for key, value in local.items() if key != "params"}
                shape["op"] = "add"
                local = {"id": str(UUID(int=2)), "name": "2", "enabled": True,
                    "params": {"temperature": -31, "texture": -21, "clarity": 25, "dehaze": -14},
                    "components": [shape, {"id": str(UUID(int=3)), "name": "3", "enabled": True,
                        "op": "subtract", "type": "brush", "points": [[.1, .3], [.8, .6]],
                        "radius": .12, "hardness": .4, "opacity": .63}]}
            cases.append({**base, "masks": [local]})
        expected = [display_rgba8(render_source(source, case, threads=1, cancelled=cancelled)) for case in cases]
    backend = _Qualification(device, cancelled)
    carrier = device.upload(pixels, alpha, cancelled)
    artifact = GpuArtifact(GpuResident(carrier, ("gpu", "qualification", "qualification"), identity=("color",)),
                           backend, (), "qualification")
    gpu_source = replace(source, pixels=DevicePixels((41,47,3)), alpha=DevicePixels((41,47)), gpu_image=artifact)
    difference = 0
    for case, reference in zip(cases, expected):
        contract = color_engine_contract(case)
        checked = contract.normalize(case, contract.version)
        if not checked.success:
            return False, "color_parameters"
        result = GpuColor(backend).execute(ToolReference("color_adjust", contract.version,
            "color_adjust.float", str(contract.version)), gpu_source, checked.data, ("qualification",), cancelled)
        actual = device.display(result.gpu_image.resident.carrier, 47, 41, cancelled)
        if actual.shape != reference.shape:
            return False, "color_shape"
        difference = max(difference, int(np.abs(actual.astype(np.int16)-reference.astype(np.int16)).max()))
        if difference > 1:
            return False, "color_numeric_" + str(difference)
    return True, ""


def qualify_geometry(device, compute, cancelled):
    with compute.borrow(cancelled, priority=2, threads=1):
        y, x = np.mgrid[:27, :33]
        pixels = np.stack(((x % 17)/16, (y % 13)/12, ((x*7+y*11)%31)/30), axis=-1).astype(np.float32)
        alpha = ((x+y)%11).astype(np.float32)/10
        source = RenderSource(pixels, alpha, "linear32", "qualification", False, (33,27), "linear_srgb")
        cases = []
        for angle in (0, 90, 180, 270, 2, -17):
            params = {**CROP_PARAMETERS.defaults(2), "rotation_angle":angle, "crop_rect":[0.1,0.07,0.91,0.93]}
            cases.append(("crop",params,execute_crop(source,params)))
        for shape in ("rect","circle","ellipse","round_rect"):
            params={**SHAPE_PARAMETERS.defaults(2),"shape":shape,"corner_radius":3.25,"rect":[0.12,0.11,0.73,0.77]}
            cases.append(("shape_crop",params,execute_shape(source,params)))
        for feather in (0,2.25):
            params={**LASSO_PARAMETERS.defaults(2),"feather":feather,"keep_inside":False,"regions":[
                {"points":[[0.03,0.12],[0.8,0.06],[0.65,0.91],[0.2,0.7]],"op":"add"},
                {"points":[[0.3,0.3],[0.52,0.27],[0.4,0.6]],"op":"subtract"}]}
            cases.append(("lasso",params,execute_lasso(source,params)))
        expected=[display_rgba8(result) for _,_,result in cases]
    backend=_Qualification(device,cancelled)
    carrier=device.upload(pixels,alpha,cancelled)
    artifact=GpuArtifact(GpuResident(carrier,("gpu","qualification","qualification")),backend,(),"qualification")
    gpu_source=replace(source,pixels=DevicePixels((27,33,3)),alpha=DevicePixels((27,33)),gpu_image=artifact)
    geometry=GpuGeometry(backend)
    difference=0
    for index,((kind,params,_),reference) in enumerate(zip(cases,expected)):
        result=geometry.execute(ToolReference(kind,2,kind+".float","2"),gpu_source,params,("qualification",index),cancelled)
        width,height=result.gpu_image.resident.carrier.size
        actual=device.display(result.gpu_image.resident.carrier,width,height,cancelled)
        if actual.shape!=reference.shape:
            return False, "geometry_shape"
        with compute.borrow(cancelled,priority=2,threads=1):
            difference=max(difference,int(np.abs(actual.astype(np.int16)-reference.astype(np.int16)).max()))
        if difference>1:
            return False, "geometry_numeric:"+kind
    return True, ""


def qualify_denoise(device, compute, cancelled):
    from ..core.tools.denoise import execute
    from .gpu_denoise import GpuDenoise
    y, x = np.mgrid[:41, :47]
    with compute.borrow(cancelled, priority=2, threads=1):
        pixels = np.stack(((x % 19)/18, (y % 17)/16, ((x*7+y*11)%37)/36), axis=-1).astype(np.float32)
        pixels[0, :3] = ((0, 0, 0), (2.5, .03, -.1), (.0003, .0008, .004))
        alpha = ((x+y)%13).astype(np.float32)/12
        source = RenderSource(pixels, alpha, "linear32", "qualification", False, (47, 41), "linear_srgb")
        # 降噪和锐化分开比：降噪结果落在两级正中间时往哪边取整由浮点误差决定，锐化会把这一级放大
        cases = [{"method": method, "strength": strength, "color_strength": color, "sharpen": 0}
                 for method in ("bilateral", "gaussian", "median")
                 for strength, color in ((55, 0), (0, 70), (100, 100))]
        cases.append({"method": "bilateral", "strength": 0, "color_strength": 0, "sharpen": 40})
        expected = [display_rgba8(execute(source, params, basic_version=3)) for params in cases]
    backend = _Qualification(device, cancelled)
    carrier = device.upload(pixels, alpha, cancelled)
    artifact = GpuArtifact(GpuResident(carrier, ("gpu", "qualification", "qualification"), identity=("denoise",)),
                           backend, (), "qualification")
    gpu_source = replace(source, pixels=DevicePixels((41, 47, 3)), alpha=DevicePixels((41, 47)), gpu_image=artifact)
    for params, reference in zip(cases, expected):
        result = GpuDenoise(backend, None, None, cancelled).execute(gpu_source, params, 3)
        actual = device.display(result.gpu_image.resident.carrier, 47, 41, cancelled)
        with compute.borrow(cancelled, priority=2, threads=1):
            difference = int(np.abs(actual.astype(np.int16)-reference.astype(np.int16)).max())
        if difference > 1:
            return False, "denoise_numeric:" + (params["method"] if params["strength"] else "sharpen")
    return True, ""


def qualification_key(adapter, compiler):
    """自检结果对应的显卡、驱动、内核修订与应用版本；其中任何一项变了就重新自检。"""
    import ops_accel
    from ..utils.app_info import APP_VERSION
    return dict({name: adapter[name] for name in ("name", "vendor", "device", "driver")},
                revision=ops_accel.GPU_REVISION, compiler=compiler, application=APP_VERSION)


def _qualification_path():
    from .storage_paths import data_root
    return data_root() / "gpu" / "qualification.json"


def stored_qualification(key):
    """同一显卡、驱动与版本上次通过的自检：(设备自检结果, 可用的源输入格式, 传统降噪是否与 CPU 一致,
    {像素算子实现: 是否与 CPU 一致})；没有时为 None。"""
    try:
        value = json.loads(_qualification_path().read_text(encoding="utf-8"))
        if value["key"] != key:
            return None
        qualification, inputs, denoise = value["qualification"], value["source_inputs"], value["denoise"]
        pixel_ops = value.get("pixel_ops", {})
        if (not isinstance(qualification, dict) or not qualification["max_lsb"] <= 1 or not isinstance(denoise, bool)
                or not isinstance(pixel_ops, dict) or any(not isinstance(item, bool) for item in pixel_ops.values())):
            return None
        return qualification, frozenset(tuple(item) for item in inputs), denoise, pixel_ops
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def store_qualification(key, qualification, source_inputs, denoise, pixel_ops):
    try:
        _write(_qualification_path(), {"key": key, "qualification": qualification,
                                       "source_inputs": [list(item) for item in source_inputs], "denoise": denoise,
                                       "pixel_ops": dict(pixel_ops)})
    except (OSError, ValueError) as error:
        logger.info("GPU 自检结果未存盘 reason=%s", error)


def _routes_path():
    from .storage_paths import data_root
    return data_root() / "gpu" / "tool_routes.json"


def _stored_routes(key, field):
    try:
        value = json.loads(_routes_path().read_text(encoding="utf-8"))
        return dict(value.get(field, {})) if value["key"] == key else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def stored_footprints(key):
    """同一显卡、驱动与版本上量到的模型会话显存（字节），键是模型文件名、大小和输入尺寸；没有时为空。"""
    try:
        return {str(name): int(size) for name, size in _stored_routes(key, "models").items()}
    except (ValueError, TypeError):
        return {}


def stored_routes(key):
    """同一显卡、驱动与版本上 AI 工具显卡路线的验收记录：{路线键: 记录}；没有时为空。"""
    return {str(name): record for name, record in _stored_routes(key, "routes").items() if isinstance(record, dict)}


_routes_lock = Lock()


def _store_routes(key, field, update):
    with _routes_lock:
        value = {"key": key, "models": _stored_routes(key, "models"), "routes": _stored_routes(key, "routes")}
        value[field] = update(value[field])
        try:
            _write(_routes_path(), value)
        except (OSError, ValueError) as error:
            logger.info("GPU 路线记录未存盘 field=%s reason=%s", field, error)


def store_footprints(key, footprints):
    _store_routes(key, "models", lambda _: footprints)


def store_route(key, route, record):
    _store_routes(key, "routes", lambda routes: {**routes, route: record})
