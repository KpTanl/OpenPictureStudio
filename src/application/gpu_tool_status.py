"""设置 → 性能与内存里“AI 工具”一行：四个用模型的工具此刻用显卡还是 CPU，以及原因。"""
from __future__ import annotations

import json

from .tool_readiness import project_tool_readiness

AI_TOOLS = ("denoise", "ai_enhance", "bg_remove", "id_photo")


def ai_tool_states(tools):
    """((工具, 状态, 已验场景数, 场景总数), ...)；显卡不可用时为空。

    状态按顺序取第一个成立的：cpu 推理选了仅 CPU，runtime 缺 GPU 运行环境，model 缺模型，
    mismatch 验收结果与 CPU 不一致，accepting 正在验收，gpu 验收通过，pending 第一次使用时验收。
    验收记录只认当前运行库、模型都还在的那些。"""
    backend, inference = tools.execution.gpu, tools.inference
    if backend.snapshot().state != "ready":
        return ()
    if not inference.device_models_enabled(planning=True):
        return tuple((tool, "cpu", 0, 0) for tool in AI_TOOLS)
    if not inference.device_runtime_ready():
        return tuple((tool, "runtime", 0, 0) for tool in AI_TOOLS)
    models = tools.models.list() if tools.models is not None else ()
    installed = {file.digest for item in models if item.usable for file in item.descriptor.files}
    runtime = [list(item[1:]) for item in inference.device_runtime_identity()[-1]]
    records = {}
    for key, record in backend.routes.stored().items():
        try:
            tool, *_, resources, files = json.loads(key)
            current = files == runtime and all(digest in installed for _, digest in resources)
        except (ValueError, TypeError):
            continue
        if current:
            records.setdefault(tool, set()).add(record.get("passed") is True)
    routes = {}
    for route in backend.routes.pending():
        if route["resources"]:
            routes.setdefault(route["reference"].tool_id, []).append(route)
    rows = {row.tool_id: row for row in project_tool_readiness(tools.resource_status(), models, ()).rows}
    result = []
    for tool in AI_TOOLS:
        row, found = rows.get(tool), records.get(tool, set())
        accepting = next((route for route in routes.get(tool, ()) if route["accepting"]), None)
        if row is None or not any(feature.resources and all(item.usable for item in feature.resources
                                                            if item.kind == "model") for feature in row.features):
            result.append((tool, "model", 0, 0))
        elif False in found:
            result.append((tool, "mismatch", 0, 0))
        elif accepting is not None:
            result.append((tool, "accepting", len(accepting["passed"]), len(accepting["required"])))
        elif True in found or any(route["ready"] for route in routes.get(tool, ())):
            result.append((tool, "gpu", 0, 0))
        else:
            result.append((tool, "pending", 0, 0))
    return tuple(result)
