from __future__ import annotations

import copy
from dataclasses import replace
import os
from threading import RLock
from types import SimpleNamespace
from typing import Callable, NamedTuple

from ..core.contracts.image_plugins import is_plugin_tool
from ..core.contracts.preview import PreviewTarget
from ..core.contracts.result import CoreResult, ErrorCode
from ..core.contracts.tools import ToolReference
from ..core.tools.color import (COLOR_UI_PARAMETERS, color_ui_contract, engine_to_ui,
                                migrate_legacy_color, reset_color_params)
from .color_initialization import BASELINE_TOOLS, baseline_color_settings, baseline_workflow, initial_identity
from .result_types import CoreOperationError
from .image_source_service import path_key
from ..core.tools.filter import FILTER_PARAMETERS, is_empty
from ..core.tools.stage_defaults import (is_color_default as _is_color_default, is_beauty_default as _is_beauty_default,
                                         is_denoise_default as _is_denoise_default, is_crop_default as _is_crop_default)
from .workflow_mapping import (WorkflowParameterError, is_chain, restore_workflow,
                               to_workflow, workflow_stages, stage_identity, stage_order)

_PATH_KEYS: dict[str, str] = {}
_PATH_KEY_LIMIT = 8192

class StageSpec(NamedTuple):
    """会话上单独放参数的步骤。后三项不填时按通用规则，见 EditSession 的 baseline_stage 等方法。"""
    attribute: str                       # EditSession 上放这一步面板参数的属性
    is_default: Callable                 # 面板参数是不是默认值；默认的不写草稿
    baseline: Callable | None = None     # 基线工作流 -> 这一步的面板参数
    normalize: Callable | None = None    # 面板参数 -> 和基线比较用的完整形式
    reset: Callable | None = None        # (基线参数或 None, 当前参数) -> 重置后的参数


def _color_baseline(workflow):
    # 基线里的调色可能是旧版参数，先迁移；基线里没有调色时取默认
    return engine_to_ui(baseline_color_settings(workflow))


def _color_ui(params):
    # 工作流里没有调色节点时面板参数为空，就是当前契约的默认值
    if not params:
        return COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
    contract = color_ui_contract(params)
    checked = contract.normalize(params, contract.version)
    if not checked.success:
        raise CoreOperationError(checked.error)
    return checked.data


def _neutral_beauty(baseline, current):
    # 数值回到 0，所选的模型留着
    if baseline is not None:
        return copy.deepcopy(baseline)
    return {key: 0 if type(value) is int else value for key, value in current.items()}


STAGE_SPECS = {
    "color_adjust": StageSpec("color_params", _is_color_default, _color_baseline, _color_ui, reset_color_params),
    "beauty": StageSpec("beauty_params", _is_beauty_default, reset=_neutral_beauty),
    "denoise": StageSpec("denoise_params", _is_denoise_default),
    "crop": StageSpec("crop_params", _is_crop_default),
}


class EditSession:
    # 这张照片上每个插件步骤用的版本：{工具: ToolReference}。去掉这一步再打开还用它，复位后才换成现在的版本
    plugin_references = {}

    def __init__(self, core, project):
        self.image_path = project.active_source.path
        self.color_params, self.beauty_params, self.denoise_params = {}, {}, {}
        self.crop_params, self.tool_params = {}, {}
        self.core = core
        self.core_id = project.session_id
        self.state_version = project.state_version
        self.project_path = None
        self._baseline_workflow = core.baseline_workflow(self.core_id).unwrap()
        self.saved_hash = self._baseline_workflow.workflow_hash()
        self.saved_version = project.state_version
        self.refresh()

    def snapshot(self):
        return copy.deepcopy({"color": self.color_params, "beauty": self.beauty_params,
                              "denoise": self.denoise_params, "crop": self.crop_params,
                              "tools": self.tool_params})

    def _restore_snapshot(self, state):
        color = state.get("color", {})
        self.color_params = migrate_legacy_color(color, ui=True) if color else {}
        self.beauty_params = copy.deepcopy(state.get("beauty", {}))
        self.denoise_params = copy.deepcopy(state.get("denoise", {}))
        self.crop_params = copy.deepcopy(state.get("crop", {}))
        self.tool_params = copy.deepcopy(state.get("tools", {}))

    def detached(self):
        clone = copy.copy(self)
        clone._restore_snapshot(self.snapshot())
        return clone

    def set_stage(self, tool_id, params):
        if tool_id in STAGE_SPECS:
            setattr(self, STAGE_SPECS[tool_id].attribute, copy.deepcopy(params))
        elif is_plugin_tool(tool_id) and params is not None:
            self.tool_params[tool_id] = copy.deepcopy(params)  # 插件可以没有参数；None 才是不用这一步
        elif not params or tool_id == "lasso" and not params.get("regions") and not params.get("draft_points"):
            self.tool_params.pop(tool_id, None)
        else:
            self.tool_params[tool_id] = copy.deepcopy(params)

    def restore_drafts(self, drafts):
        """放回草稿里的各步。插件步骤的草稿带着版本，见 EditSessionService.write_drafts。"""
        plugins = {tool_id: node for tool_id, node in drafts.items() if is_plugin_tool(tool_id)}
        self.plugin_references = {tool_id: ToolReference.from_dict(node) for tool_id, node in plugins.items()}
        for tool_id, params in drafts.items():
            self.set_stage(tool_id, params["settings"] if tool_id in plugins else params)

    def plugin_nodes(self):
        """现在的插件步骤：{工具: 带版本的完整参数}。"""
        return {node.params["tool_id"]: node.params for node in self._raw_workflow.nodes
                if node.node_type == "tool" and is_plugin_tool(node.params["tool_id"])}

    def _remember_plugins(self):
        used = {tool_id: ToolReference.from_dict(node) for tool_id, node in self.plugin_nodes().items()}
        self.plugin_references = {**{tool_id: reference for tool_id, reference in self.plugin_references.items()
                                     if self.core.tools.has_version(reference)}, **used}

    def read_only_result(self):
        """照片只能看的原因：缺的插件、停用的工具，或者面板编辑不了的工作流。"""
        issue = self.issues[0]
        return CoreResult.fail(issue["code"], issue["message_key"], details=issue["details"])

    def missing_plugins(self):
        """没有装的插件步骤：((工具, 版本), …)。照片还有别的问题时为空，去掉这几步也编辑不了。"""
        if (any(issue["message_key"] != "error.plugin.not_installed" for issue in self.issues)
                or not is_chain(self._raw_workflow)):
            return ()
        return tuple((issue["details"]["tool_id"], issue["details"]["version"]) for issue in self.issues)

    def _without_missing_plugins(self):
        missing = {tool_id for tool_id, _ in self.missing_plugins()}
        nodes = []
        for node in self._raw_workflow.nodes:
            if stage_identity(node) not in missing:
                nodes.append(replace(node, inputs=(nodes[-1].node_id,) if nodes else ()))
        return replace(self._raw_workflow, nodes=tuple(nodes), edges=())

    def remove_missing_plugins(self):
        result = self.core.edit_workflow(self.core_id, self._without_missing_plugins(),
                                         label="adjust", expected_version=self.state_version)
        if result.success:
            self.refresh()
        return result

    def refresh(self):
        result = self.core.get_session(self.core_id)
        if not result.success:
            raise ValueError(result.error.code)
        self._raw_workflow = copy.deepcopy(result.data.draft_workflow)
        inspected = self.core.project_capabilities(self.core_id, verify_resources=False)
        self.issues = inspected.data["issues"] if inspected.success else [inspected.error.to_dict()]
        from ..core.tools.enhancement import model_gaps_editable
        self.read_only = bool(self.issues) and not model_gaps_editable(self._raw_workflow, self.issues)
        if not self.read_only:
            try:
                restore_workflow(self, self._raw_workflow)
            except ValueError:
                self.read_only = True
                self.issues = [{"code": "UI_WORKFLOW_UNSUPPORTED", "message_key": "studio.unsupported_workflow", "details": {}}]
        if self.read_only:
            self._restore_snapshot({})
        self._remember_plugins()
        self.history_revision = result.data.current_revision.revision_id
        self.state_version = result.data.state_version
        self.source_size = self.core.source_size(self.core_id)
        self.has_history_image = bool(result.data.current_revision.artifact_refs)
        self._mapped_generation = self.core.tools.generation


    def refresh_availability(self):
        current = self.core.get_session(self.core_id)
        if not current.success:
            return self.read_only
        inspected = self.core.project_capabilities(self.core_id, verify_resources=False)
        issues = inspected.data["issues"] if inspected.success else [inspected.error.to_dict()]
        if issues or self.read_only:
            self.refresh()
        else:
            self.issues = issues
            self._remember_plugins()
        return self.read_only


    def sync(self, label="adjust", *, edit_group=None, expected_version=None, expected_tools=None, expected_source=None,
             restoring=False):
        expected_version = self.state_version if expected_version is None else expected_version
        if edit_group is None:
            ended = self.core.end_edit_group(self.core_id)
            if not ended.success:
                return ended
        if self.read_only:
            return self.read_only_result()
        if (self._mapped_snapshot == self.snapshot()
                and self._mapped_generation == self.core.tools.generation):
            current = self.core.get_session(self.core_id)
            if current.success and current.data.state_version == self.state_version:
                return current
        try:
            workflow = to_workflow(self)
        except WorkflowParameterError as error:
            return error.result
        except ValueError:
            return CoreResult.fail(ErrorCode.TOOL_INCOMPATIBLE, "error.tool.incompatible")
        result = self.core.edit_workflow(self.core_id, workflow, label=label, edit_group=edit_group,
            expected_version=expected_version, expected_tools=expected_tools, expected_source=expected_source,
            restoring=restoring)
        if result.success:
            self._raw_workflow = copy.deepcopy(result.data.draft_workflow)
            self._mapped_workflow = copy.deepcopy(result.data.draft_workflow)
            self._mapped_snapshot = self.snapshot()
            self._remember_plugins()
            inspected = self.core.project_capabilities(self.core_id, verify_resources=False)
            self.issues = inspected.data["issues"] if inspected.success else [inspected.error.to_dict()]
            self.history_revision = result.data.current_revision.revision_id
            self.state_version = result.data.state_version
            self.has_history_image = bool(result.data.current_revision.artifact_refs)
            self._mapped_generation = self.core.tools.generation
        return result


    def render_snapshot(self, editing_tool=None, *, preview_target=None, color_candidate=None):
        preview_target = preview_target or PreviewTarget()
        target_session = self
        if color_candidate is not None:
            target_session = self.detached()
            target_session.color_params = copy.deepcopy(color_candidate)
        if incomplete := self.read_only and bool(self.missing_plugins()):  # 缺插件：照常算，只是没有那几步
            workflow = self._without_missing_plugins()
        else:
            workflow = to_workflow(target_session, editing_tool, preview_target)
        return SimpleNamespace(core_id=self.core_id, workflow=workflow,
                               read_only=self.read_only and not incomplete, revision_id=self.history_revision,
                               state_version=self.state_version, preview_target=preview_target)


    def mixer_sampling_request(self, snapshot, epoch):
        from ..core.mixer_sampling import MixerSamplingRequest
        for node in snapshot.workflow.nodes:
            if stage_identity(node) == "color_adjust":
                return MixerSamplingRequest(target_node=node.node_id, epoch=epoch)
        _, ordered = stage_order(self)
        position = ordered.index("color_adjust")
        before = next((node.node_id for node in snapshot.workflow.nodes
                       if stage_identity(node) in ordered
                       and ordered.index(stage_identity(node)) > position), None)
        return MixerSamplingRequest(before_node=before, epoch=epoch)


    def stages(self):
        """当前草稿里的各步骤及其面板参数，按处理顺序。"""
        return workflow_stages(self._raw_workflow)


    def stage_node(self, tool_id):
        return next((copy.deepcopy(node) for node in self._raw_workflow.nodes if stage_identity(node) == tool_id), None)


    def revision_stages(self, revision_id):
        """某个历史修订里的各步骤及其面板参数；修订不存在时为空。"""
        result = self.core.revision_workflow(self.core_id, revision_id)
        return workflow_stages(result.data) if result.success else {}


    def timeline(self):
        """当前这条历史线：自旧到新的修订与当前修订的位置；会话已不存在时为 None。"""
        result = self.core.history_timeline(self.core_id)
        return result.data if result.success else None


    def checkout(self, revision_id):
        """回到历史线上的某一步；往回走时沿途各步仍可以重做。"""
        result = self.core.checkout(self.core_id, revision_id, expected_state=self.state_version, keep_redo_path=True)
        if result.success:
            self.refresh()
        return result


    def assistant_proposal(self, adjustments, defaults, *, base_workflow=None):
        """把 AI 按工具分组的改动叠到当前参数上，得到候选工作流；会话本身不变。

        adjustments 形如 {"color": {...}, "beauty": {...}}；defaults 是还没进入本次编辑的工具的起始参数
        （例如美颜所选的人脸模型）。没有美颜步骤时按默认次序加入。"""
        proposal = self.detached()
        if base_workflow is not None:
            restore_workflow(proposal, base_workflow)
        color = adjustments.get("color", {})
        if color:
            proposal.color_params = {**COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version),
                                     **proposal.color_params, **color}
        beauty = adjustments.get("beauty", {})
        if beauty:
            proposal.beauty_params = {**defaults.get("beauty", {}), **proposal.beauty_params, **beauty}
        if adjustments.get("filter"):
            current = proposal.stage_params("filter") or FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
            params = {**current, **adjustments["filter"]}
            proposal.set_stage("filter", {} if is_empty(params) else params)
        return to_workflow(proposal)


    def undo_redo_state(self):
        result = self.core.history_state(self.core_id)
        return ((result.data["can_undo"], result.data["can_redo"])
                if result.success else (False, False))


    def can_undo(self):
        return self.undo_redo_state()[0]


    def can_redo(self):
        return self.undo_redo_state()[1]


    def undo(self):
        result = self.core.undo(self.core_id)
        if result.success:
            self.refresh()
        return result.success


    def redo(self):
        result = self.core.redo(self.core_id)
        if result.success:
            self.refresh()
        return result.success


    def has_unsaved_changes(self):
        state = self.core.get_session(self.core_id)
        return state.success and (getattr(self, "source_relocated", False) and bool(self.project_path)
                                  or state.data.draft_workflow.workflow_hash() != self.saved_hash)


    def baseline_stage(self, tool_id):
        """这一步在基线（照片刚打开时的工作流）里的面板参数；基线里没有这一步时为 None。"""
        spec = STAGE_SPECS.get(tool_id)
        if spec is not None and spec.baseline is not None:
            return spec.baseline(self._baseline_workflow)
        return copy.deepcopy(workflow_stages(self._baseline_workflow).get(tool_id))


    def stage_params(self, tool_id):
        spec = STAGE_SPECS.get(tool_id)
        return getattr(self, spec.attribute) if spec is not None else self.tool_params.get(tool_id)


    def stage_modified(self, tool_id):
        """这一步离开了基线。基线里没有这一步时：单独放参数的步骤看是不是默认值，其他工具看在不在。"""
        spec = STAGE_SPECS.get(tool_id)
        params = self.stage_params(tool_id)
        baseline = self.baseline_stage(tool_id)
        if baseline is None:
            return not spec.is_default(params) if spec is not None else params is not None
        if spec is not None and spec.normalize is not None:
            params = spec.normalize(params)
        return params != baseline


    def modified_stages(self):
        """离开了基线的步骤：会话里有的，加上基线里有、现在去掉了的。"""
        stages = {*STAGE_SPECS, *self.tool_params, *workflow_stages(self._baseline_workflow)}
        return frozenset(tool_id for tool_id in stages if self.stage_modified(tool_id))


    def is_dirty(self):
        return to_workflow(self).workflow_hash() != self._baseline_workflow.workflow_hash()


    def reset_all(self):
        if self.read_only:
            return self.read_only_result()
        result = self.core.edit_workflow(self.core_id, self._baseline_workflow, label="reset", expected_version=self.state_version)
        if result.success:
            self.refresh()
        return result


    def reset_stage(self, stage):
        """把一步放回基线：基线里有这一步就取基线的参数，没有就去掉。"""
        if self.read_only:
            return
        spec = STAGE_SPECS.get(stage)
        baseline = self.baseline_stage(stage)
        if spec is not None:
            current = getattr(self, spec.attribute)
            reset = spec.reset or (lambda base, _current: copy.deepcopy(base) if base is not None else {})
            setattr(self, spec.attribute, reset(baseline, current))
        elif baseline is not None:
            self.tool_params[stage] = baseline
        else:
            self.tool_params.pop(stage, None)
            self.plugin_references = {tool_id: reference for tool_id, reference in self.plugin_references.items()
                                      if tool_id != stage}


class EditSessionService:
    def __init__(self, core, drafts, *, supported_tools, resolve_tool=lambda tool: tool):
        self.core, self.drafts = core, drafts
        self.supported_tools = frozenset(tool_id for tool_id in supported_tools
                                         if tool_id != "grid_crop" and not is_plugin_tool(tool_id))
        self.resolve_tool = resolve_tool
        self._sessions = {}
        self._registry_lock = RLock()

    @staticmethod
    def key(path):
        # 解析真实路径要访问文件系统；界面每帧会按路径查会话几十次，同一写法只解析一次
        key = _PATH_KEYS.get(path)
        if key is None:
            if len(_PATH_KEYS) >= _PATH_KEY_LIMIT:
                _PATH_KEYS.clear()
            key = _PATH_KEYS[path] = path_key(path)
        return key

    def get(self, path):
        with self._registry_lock:
            return self._sessions.get(self.key(path)) if path else None

    def session_id(self, path):
        with self._registry_lock:
            session = self._sessions.get(self.key(path)) if path else None
            return session.core_id if session is not None else None

    def sessions(self):
        with self._registry_lock:
            return tuple(self._sessions.values())

    def initial_workflow(self, path, *, raw_display_mode, non_raw_display_mode, drafts=None):
        current = self.get(path)
        if current is not None:
            return self.core.baseline_workflow(current.core_id).unwrap()
        values = self.drafts.for_image(os.path.normpath(path)) if drafts is None else drafts
        identity = initial_identity(values,
            is_raw=self.core.image_sources.supports_quick_preview(path), raw_display_mode=raw_display_mode,
            non_raw_display_mode=non_raw_display_mode)
        return baseline_workflow(self.core.tools, identity)

    def adopt(self, project, *, restore_drafts=True, path=None):
        path = os.path.normpath(path or project.active_source.path)
        current = self.get(path)
        if current is not None:
            if current.core_id != project.session_id:
                return CoreResult.fail(ErrorCode.STALE_CANDIDATE, "error.agent.stale_candidate")
            current.refresh()
            return CoreResult.ok(current)
        session = EditSession(self.core, project)
        session.image_path = path
        if restore_drafts and not session.read_only:
            session.restore_drafts(self._known(self.drafts.for_image(path)))
            synced = session.sync(restoring=True)
            if not synced.success or session.issues:
                session.refresh()
            if not synced.success:
                return synced
        with self._registry_lock:
            self._sessions[self.key(path)] = session
        return CoreResult.ok(session)

    def workflow_from_drafts(self, initial, drafts):
        projection = EditSession.__new__(EditSession)
        projection.core = self.core
        projection.read_only = False
        restore_workflow(projection, initial)
        projection.restore_drafts(self._known(drafts))
        return to_workflow(projection)

    def _known(self, drafts):
        drafts = {self.resolve_tool(tool_id): params for tool_id, params in drafts.items()}
        return {tool_id: params for tool_id, params in drafts.items()
                if tool_id in self.supported_tools or is_plugin_tool(tool_id)}

    def attach(self, session):
        previous = self.get(session.image_path)
        if previous is not None and previous.core_id != session.core_id:
            self.core.close_session(previous.core_id)
        with self._registry_lock:
            self._sessions[self.key(session.image_path)] = session

    def close(self, path):
        with self._registry_lock:
            session = self._sessions.pop(self.key(path), None)
        if session is not None:
            self.core.close_session(session.core_id)
        return session

    def rekey(self, old_path, new_path, session_id):
        with self._registry_lock:
            previous = self._sessions.get(self.key(old_path))
            target = self._sessions.get(self.key(new_path))
            if previous is None or previous.core_id != session_id or target is not None and target is not previous:
                raise ValueError("library.target_occupied")
            self._sessions.pop(self.key(old_path))
            previous.image_path = new_path
            previous.refresh()
            previous.source_relocated = True
            self._sessions[self.key(new_path)] = previous
            return previous

    def write_drafts(self, session):
        # 插件步骤连同版本一起记，重开后还用原来的版本。撤销可能回到缺插件、只能看的状态，这时也要记
        plugins = {**{tool: None for tool in self.drafts.for_image(session.image_path) if is_plugin_tool(tool)},
                   **session.plugin_nodes()}
        if session.read_only:
            self.drafts.update_drafts(session.image_path, plugins)
            return CoreResult.ok(self.drafts.version)
        updates = {tool: getattr(session, spec.attribute) if not spec.is_default(getattr(session, spec.attribute)) else None
                   for tool, spec in STAGE_SPECS.items()}
        if "face_locator_model" in session.beauty_params:
            updates["beauty"] = session.beauty_params
        for tool in self.supported_tools - STAGE_SPECS.keys():
            updates[tool] = session.tool_params.get(tool)
        updates.update(plugins)
        for tool in BASELINE_TOOLS.keys() & (STAGE_SPECS.keys() | self.supported_tools):
            # 基线里可能有的步骤：参数不空、已有草稿或基线不是默认时总是显式写入，没有这一步时写 {}，
            # 重开时按草稿还原，不会被「图片显示」加回来或去掉
            spec = STAGE_SPECS.get(tool)
            params, baseline = session.stage_params(tool), session.baseline_stage(tool)
            if (params or self.drafts.has_draft(session.image_path, tool)
                    or not (spec.is_default(baseline) if spec is not None else baseline is None)):
                try:
                    updates[tool] = spec.normalize(params) if spec is not None else params or {}
                except (CoreOperationError, ValueError) as error:
                    return CoreResult.from_exception(error, code=ErrorCode.PARAMETER_INVALID,
                                                     message_key="error.workflow.params")
        self.drafts.update_drafts(session.image_path, updates)
        return CoreResult.ok(self.drafts.version)

    def sync(self, session, label="adjust", **options):
        result = session.sync(label, **options)
        if not result.success:
            session.refresh()
            return result
        written = self.write_drafts(session)
        return result if written.success else written

    def refresh(self, session_id):
        session = next((value for value in self._sessions.values() if value.core_id == session_id), None)
        if session is None:
            return CoreResult.fail(ErrorCode.SESSION_NOT_FOUND, "error.session.not_found")
        session.refresh()
        written = self.write_drafts(session)
        return CoreResult.ok(session) if written.success else written

