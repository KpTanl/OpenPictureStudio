"""观感的事都在这里：「图片显示」给新照片的起点、基线里各工具的参数、旧版观感改用滤镜。

「OPS 观感」分两层：RAW 的出片底子留在调色（观感「标准」），风格层是内置滤镜「OPS 观感」。
"""
from ..core.contracts import WorkflowGraph, WorkflowNode
from ..core.contracts.image_display import (DEFAULT_NON_RAW_DISPLAY_MODE, DEFAULT_RAW_DISPLAY_MODE,
                                            NonRawDisplayMode, RawDisplayMode)
from ..core.tools.color import (COLOR_PARAMETERS, COLOR_UI_PARAMETERS, OPS_LOOK, RAW_BASE_LOOK, canonical_look,
                                color_engine_contract, color_ui_contract, is_color_default_ui, migrate_legacy_color)
from ..core.tools.filter import FILTER_PARAMETERS
from .result_types import CoreOperationError

# 内置滤镜「OPS 观感」的 LUT，在 resources/luts 里，发布后不改
OPS_FILTER_LUT = "d91884b1ce4ac01e67b3dbafaf896313b282ec501a889cb654aa254b8d5d1bc7"
# 基线里可能有的工具和它们的节点编号，按处理顺序
BASELINE_TOOLS = {"color_adjust": "color", "filter": "filter"}


def ops_filter():
    return {**FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version), "lut": OPS_FILTER_LUT}


def display_look(*, is_raw, raw_display_mode=DEFAULT_RAW_DISPLAY_MODE,
                 non_raw_display_mode=DEFAULT_NON_RAW_DISPLAY_MODE):
    """「图片显示」给新照片的起点：(调色的观感, 带不带「OPS 观感」滤镜)。"""
    mode = RawDisplayMode(raw_display_mode) if is_raw else NonRawDisplayMode(non_raw_display_mode)
    if mode == RawDisplayMode.ORIGINAL:
        return "none", False
    return (RAW_BASE_LOOK if is_raw else "none"), True


def color_draft_has_state(params):
    return bool({"look", "process_version"} & params.keys()) or not is_color_default_ui(params)


def initial_identity(drafts, *, is_raw, raw_display_mode, non_raw_display_mode=DEFAULT_NON_RAW_DISPLAY_MODE):
    """照片刚打开时的基线：(观感, 处理版本, 带不带「OPS 观感」滤镜)。

    完全没有草稿时都按「图片显示」。有草稿时观感取调色草稿；滤镜只在有滤镜草稿时按「图片显示」带上，
    0.17.2 留下的草稿因此不会多出一个滤镜。"""
    look, with_filter = display_look(is_raw=is_raw, raw_display_mode=raw_display_mode,
                                     non_raw_display_mode=non_raw_display_mode)
    defaults = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
    color = drafts.get("color_adjust")
    if color is not None:
        migrated = migrate_legacy_color(color, ui=True)
        contract = color_ui_contract(migrated)
        checked = contract.normalize(migrated, contract.version)
        if not checked.success:
            raise CoreOperationError(checked.error)
        if color_draft_has_state(color):
            return checked.data["look"], checked.data["process_version"], with_filter and "filter" in drafts
        drafts = {tool: params for tool, params in drafts.items() if tool != "color_adjust"}
    if not drafts:
        return look, defaults["process_version"], with_filter
    return defaults["look"], defaults["process_version"], with_filter and "filter" in drafts


def baseline_settings(identity):
    """基线里每个工具的参数，按处理顺序；不在基线里的工具不列。"""
    look, process_version, with_filter = identity
    settings = {}
    latest = COLOR_PARAMETERS.defaults(COLOR_PARAMETERS.version)
    if (look, process_version) != (latest["look"], latest["process_version"]):
        contract = color_engine_contract({"look": look, "process_version": process_version})
        settings["color_adjust"] = {**contract.defaults(contract.version), "look": look, "process_version": process_version}
    if with_filter:
        settings["filter"] = ops_filter()
    return settings


def baseline_workflow(tools, identity):
    nodes = []
    for tool_id, settings in baseline_settings(identity).items():
        reference = tools.effect_reference(tool_id, settings).unwrap()
        nodes.append(WorkflowNode(BASELINE_TOOLS[tool_id], "tool", reference.to_params(settings),
                                  inputs=(nodes[-1].node_id,) if nodes else ()))
    return WorkflowGraph(nodes=tuple(nodes))


def baseline_color_settings(workflow):
    for node in workflow.nodes:
        if node.node_type == "color_adjust":
            settings = node.params
        elif node.node_type == "tool" and node.params.get("tool_id") == "color_adjust":
            settings = node.params["settings"]
        else:
            continue
        migrated = migrate_legacy_color(settings)
        contract = color_engine_contract(migrated)
        return contract.normalize(migrated, contract.version).unwrap()
    return COLOR_PARAMETERS.defaults(COLOR_PARAMETERS.version)


def _filter_settings(workflow):
    return next((node.params["settings"] for node in workflow.nodes
                 if node.node_type == "tool" and node.params.get("tool_id") == "filter"), None)


def viewer_matches_baseline(workflow, *, is_raw, raw_display_mode,
                            non_raw_display_mode=DEFAULT_NON_RAW_DISPLAY_MODE):
    """看图的画面和这条工作流的观感一样：调色的观感相同，滤镜也相同。"""
    if is_raw and RawDisplayMode(raw_display_mode) == RawDisplayMode.CAMERA:
        return False
    look, with_filter = display_look(is_raw=is_raw, raw_display_mode=raw_display_mode,
                                     non_raw_display_mode=non_raw_display_mode)
    return (canonical_look(baseline_color_settings(workflow)["look"]) == look
            and _filter_settings(workflow) == (ops_filter() if with_filter else None))


def can_migrate_legacy_look(session):
    """调色里的旧版 OPS 观感能改用滤镜：观感是 ops_v2，滤镜里没有别的 LUT。"""
    color = session.color_params
    lut = (session.tool_params.get("filter") or {}).get("lut", "")
    return (not session.read_only and canonical_look(color.get("look")) == OPS_LOOK
            and color.get("process_version") == 4 and lut in ("", OPS_FILTER_LUT))


def migrate_legacy_look(session):
    """改用滤镜：调色换成「标准」（JPG 等换成原彩），滤镜的 LUT 换成「OPS 观感」，滤镜里其他效果不动。

    只改会话上的参数，由调用方同步成一步历史。"""
    is_raw = session.core.image_sources.supports_quick_preview(session.image_path)
    session.color_params = {**session.color_params, "look": RAW_BASE_LOOK if is_raw else "none"}
    session.set_stage("filter", {**ops_filter(), **session.tool_params.get("filter", {}), "lut": OPS_FILTER_LUT})
