from __future__ import annotations

import copy
import os
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

from ..core.contracts import WorkflowGraph, WorkflowNode
from ..core.contracts.result import CoreOperationError
from ..core.tools.color import (COLOR_SYNC_FIELDS, COLOR_STYLE_FIELDS, color_identity, engine_to_ui,
                                exposure_centiev, normalize_sync_fields, sync_color_settings, sync_field_values,
                                COLOR_SYNC_COMPATIBILITY, canonical_look, is_legacy_look, ui_to_engine)
from ..core.tools.filter import is_empty as is_empty_filter
from .assistant_models import photo_object_key
from .assistant_tools import BATCH_SYNC_FIELDS, FILTER, LOCKS, lock_of, lock_paths, with_adjustments
from .photo_matching import MATCH_ITEMS, match_sample, read_photo
from .style_workflow import PhotoEdit, before_style, filter_problem, parameter_writes, restyle, reusable_delta
from .workflow_mapping import restore_workflow, to_workflow, workflow_stages
from .color_initialization import baseline_color_settings


def normalize_batch_fields(fields):
    if not isinstance(fields, (list, tuple)) or not fields or any(not isinstance(field, str) for field in fields):
        raise ValueError("batch.invalid_fields")
    color = [field for field in fields if field != "filter"]
    return (("filter",) if "filter" in fields else ()) + (normalize_sync_fields(color) if color else ())


def _normalized_filter(settings):
    params = FILTER.full(settings)
    return None if is_empty_filter(params) else params


@dataclass(frozen=True)
class PhotoSelection:
    selected: tuple[str, ...]
    filtered: tuple[str, ...]
    active: str | None
    list_version: int
    filter_revision: int


@dataclass
class BatchItem:
    path: str
    drafts: dict
    session_id: str | None = None
    before_version: int | None = None
    before_revision: str = ""
    after_revision: str = ""
    source: object = None
    candidate: WorkflowGraph | None = None
    status: str = "pending"
    error: dict | None = None
    draft_version: int | None = None
    undone: bool = False
    warnings: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()
    limits: tuple[dict, ...] = ()
    before_hash: str = ""
    calibration: dict = field(default_factory=dict)  # 按样板算出的曝光、色温和色调
    unmatched: dict = field(default_factory=dict)    # 没能按样板算的项目和原因
    render_contract: str = ""
    captured_source_hash: str = ""


class BatchValidationError(ValueError):
    def __init__(self, key, **details):
        super().__init__(key)
        self.details = details


@dataclass
class PhotoBatch:
    id: str
    operation: str
    items: tuple[BatchItem, ...]
    sample_ui: dict
    sample_version: int
    sample_name: str
    fields: tuple[str, ...] = ()
    delta: int = 0
    origin: str = "manual"
    active: bool = False
    save_state: str = "pending"
    save_error: dict | None = None
    tool_generation: int = 0
    started: bool = False
    raw_display_mode: str = "ops"
    non_raw_display_mode: str = "original"
    expired: bool = False
    sample_filter: dict | None = None
    sample_raw: bool = False
    locks: dict = field(default_factory=dict)
    style: dict | None = None  # 套用风格：id、name、sample（样例）、strength、notes（整批都适用的说明）
    calibrate: bool = False    # 套风格之前，先按样板统一曝光和白平衡
    sample_path: str = ""
    readings: dict = field(default_factory=dict)  # 路径: 从文件头读到的拍摄参数
    checked: bool = False
    progress: int = 0          # 已经检查了几张


class PhotoBatchService:
    def __init__(self, sessions, *, agent=None):
        self.sessions = sessions
        self.core = sessions.core
        self._contexts = OrderedDict()
        self._batches = OrderedDict()
        self.agent = agent
        self.calibration_guard = lambda batch_id: True
        self.calibration_preflight = lambda batch_id, cancelled: None

    def capture(self, selection, *, raw_display_mode="ops", non_raw_display_mode="original"):
        sample = self.sessions.get(selection.active)
        sample_ui = copy.deepcopy(sample.color_params if sample is not None else {})
        if sample is not None:
            sample_ui = {**sample.baseline_stage("color_adjust"), **sample_ui}
        scope = uuid.uuid4().hex
        context = {"selection": selection, "sample_ui": sample_ui,
                   "sample_version": color_identity(sample_ui, ui=True)[1],
                   "sample_name": os.path.basename(selection.active or ""),
                   "sample_snapshot": scope + ":sample" if sample is not None else "",
                   "sample_session": sample.core_id if sample is not None else None,
                   "sample_revision": sample.history_revision if sample is not None else "",
                   "sample_state": sample.state_version if sample is not None else None,
                   "sample_filter": copy.deepcopy(sample.tool_params.get("filter")) if sample is not None else None,
                   "sample_raw": bool(selection.active) and self.core.image_sources.supports_quick_preview(selection.active),
                   "raw": raw_display_mode, "non_raw": non_raw_display_mode}
        self._contexts[scope] = context
        while len(self._contexts) > 32:
            self._contexts.popitem(last=False)
        return self.context(scope)

    def context(self, scope):
        context = self._contexts.get(scope)
        if context is None:
            raise ValueError("batch.scope_expired")
        selection = context["selection"]
        return {"scope": scope, "selected_count": len(selection.selected),
                "filtered_count": len(selection.filtered), "sample_name": context["sample_name"],
                "sample_snapshot": context["sample_snapshot"], "fields": list(BATCH_SYNC_FIELDS),
                "sample_revision": context["sample_revision"],
                "default_fields": list(COLOR_STYLE_FIELDS), "list_version": selection.list_version,
                "filter_revision": selection.filter_revision, "raw": context["raw"], "non_raw": context["non_raw"]}

    def context_current(self, scope, selection):
        """捕获后样板没有新编辑、选片范围没有变化。"""
        context = self._contexts.get(scope)
        if context is None or context["selection"] != selection:
            return False
        if context["sample_session"] is None:
            return True
        state = self.core.get_session(context["sample_session"])
        return state.success and state.data.state_version == context["sample_state"]

    def create(self, scope, operation, *, fields=(), delta_ev=0, range_kind="selected",
               sample_snapshot=None, origin="manual", locks=None, style=None, sample_id="", strength=100, calibrate=False):
        context = self._contexts.get(scope)
        if context is None:
            raise ValueError("batch.scope_expired")
        if operation not in ("sync", "exposure", "style") or range_kind not in ("selected", "filtered"):
            raise ValueError("batch.invalid_fields")
        selection = context["selection"]
        paths = selection.selected if range_kind == "selected" else selection.filtered
        if operation == "sync":
            if not context["sample_snapshot"] or sample_snapshot != context["sample_snapshot"]:
                raise ValueError("batch.sample_expired")
            fields = normalize_batch_fields(fields)
            sample_filter = _normalized_filter(context["sample_filter"])
            if "filter" in fields and sample_filter and sample_filter["lut"] and not self.core.tools.lut_assets.has(sample_filter["lut"]):
                raise ValueError("batch.filter_lut_missing")
            paths = tuple(path for path in paths if self.sessions.key(path) != self.sessions.key(selection.active))
        if calibrate and not context["sample_snapshot"]:
            raise ValueError("batch.sample_expired")
        chosen = self._chosen_style(style, sample_id, strength) if operation == "style" else None
        delta = exposure_centiev(delta_ev) if operation == "exposure" else 0
        if not paths:
            raise ValueError("batch.no_targets")
        items, seen = [], set()
        for path in paths:
            key = self.sessions.key(path)
            if key in seen:
                continue
            seen.add(key)
            item = BatchItem(path, self.sessions.drafts.for_image(os.path.normpath(path)))
            session = self.sessions.get(path)
            if session is not None:
                self._capture_item(item, session)
            items.append(item)
        batch = PhotoBatch(uuid.uuid4().hex, operation, tuple(items), copy.deepcopy(context["sample_ui"]),
                           context["sample_version"], context["sample_name"], tuple(fields), delta, origin,
                           tool_generation=self.core.tools.generation, raw_display_mode=context["raw"],
                           non_raw_display_mode=context["non_raw"], sample_filter=copy.deepcopy(context["sample_filter"]),
                           sample_raw=context["sample_raw"], locks=self._lock_snapshot(locks), style=chosen,
                           calibrate=calibrate, sample_path=selection.active or "")
        if chosen is not None:
            batch.sample_version = color_identity(chosen["sample"]["full_color"], ui=True)[1]
        if operation == "exposure":
            # 曝光增减与样板无关：以本批目标中张数最多的处理版本为参照（并列取较新），其余逐张跳过
            versions = []
            for item in batch.items:
                try:
                    versions.append(self._target_identity(batch, item)[1])
                except (ValueError, CoreOperationError):
                    continue
            batch.sample_version = (max(set(versions), key=lambda version: (versions.count(version), version))
                                    if versions else None)
        self._batches[batch.id] = batch
        return batch.id

    @staticmethod
    def _lock_snapshot(locks):
        return {key: tuple(items) for key, items in (locks or {}).items() if items}

    @staticmethod
    def _chosen_style(style, sample_id, strength):
        """整批用同一个样例；风格有多个样例时必须指明用哪一个。"""
        samples = (style or {}).get("samples") or ()
        sample = next((item for item in samples if item["id"] == sample_id), None) if sample_id else (
            samples[0] if len(samples) == 1 else None)
        if sample is None:
            raise ValueError("batch.style_sample" if samples else "batch.style_missing")
        if type(strength) is not int or not 1 <= strength <= 100:
            raise ValueError("batch.invalid_fields")
        problem = filter_problem(sample)
        notes = (("batch.style_beauty",) if reusable_delta(sample)["beauty"] else ()) + (
            ("batch.style_" + problem,) if problem else ())
        return {"id": style["id"], "name": style["name"], "sample": copy.deepcopy(sample), "strength": strength, "notes": notes}

    def get(self, batch_id):
        batch = self._batches.get(batch_id)
        if batch is None:
            raise ValueError("batch.expired")
        return batch

    def expire_path(self, path):
        key = self.sessions.key(path)
        for scope, context in tuple(self._contexts.items()):
            selection = context["selection"]
            if any(self.sessions.key(p) == key for p in (*selection.selected, *selection.filtered, selection.active or "")):
                self._contexts.pop(scope)
        for batch in self._batches.values():
            if any(self.sessions.key(item.path) == key for item in batch.items):
                batch.expired = True

    def _capture_item(self, item, session):
        state = self.core.get_session(session.core_id).unwrap()
        item.session_id = session.core_id
        item.before_version = state.state_version
        item.before_revision = state.current_revision.revision_id
        item.source = self.core.source_identity(session.core_id)

    def _open_session(self, item):
        session = self.sessions.get(item.path)
        if session is not None and session.read_only:
            raise CoreOperationError(session.read_only_result().error)
        return session

    def _draft_workflow(self, batch, item):
        """还没打开的照片：按草稿还原的工作流，和它的基线。"""
        initial = self.sessions.initial_workflow(item.path, drafts=item.drafts,
            raw_display_mode=batch.raw_display_mode, non_raw_display_mode=batch.non_raw_display_mode)
        workflow = self.sessions.workflow_from_drafts(initial, item.drafts)
        checked = self.core.tools.validate(workflow, allow_model_gaps=True)
        if not checked.success:
            raise CoreOperationError(checked.error)
        return workflow, initial

    def _target_identity(self, batch, item):
        """目标照片的 (调色观感, 处理版本, 滤镜参数或 None, 是不是 RAW)。"""
        raw = self.core.image_sources.supports_quick_preview(item.path)
        session = self._open_session(item)
        if session is not None:
            look, version = color_identity(session.color_params or session.baseline_stage("color_adjust"), ui=True)
            return look, version, session.tool_params.get("filter"), raw
        workflow, initial = self._draft_workflow(batch, item)
        look, version = color_identity(item.drafts.get("color_adjust") or baseline_color_settings(initial), ui=True)
        return look, version, workflow_stages(workflow).get("filter"), raw

    @staticmethod
    def _color_look_differs(batch, look, raw):
        """调色观感不同：两边都是 RAW，或有一边是旧版观感（JPG 没有「标准」）。"""
        sample = color_identity(batch.sample_ui, ui=True)[0]
        compared = raw and batch.sample_raw or is_legacy_look(look) or is_legacy_look(sample)
        return compared and canonical_look(look) != canonical_look(sample)

    @classmethod
    def _look_differs(cls, batch, look, filter_settings, raw):
        """观感不同：滤镜不同，或调色观感不同。"""
        return (_normalized_filter(filter_settings) != _normalized_filter(batch.sample_filter)
                or cls._color_look_differs(batch, look, raw))

    def preflight(self, batch_id):
        batch = self.get(batch_id)
        for index in range(len(batch.items)):
            self.preflight_item(batch_id, index)
        batch.checked = True
        return self.summary(batch_id)

    def unread(self, batch_id, index):
        """检查这张照片之前，还要从哪些文件读拍摄参数。"""
        batch = self.get(batch_id)
        return tuple(path for path in dict.fromkeys((batch.sample_path, batch.items[index].path))
                     if batch.calibrate and path not in batch.readings)

    def read_photos(self, batch_id, paths, cancelled):
        """在后台线程里调用。"""
        readings = self.get(batch_id).readings
        for path in paths:
            readings[path] = read_photo(self.core.image_sources, path, cancelled)

    def preflight_item(self, batch_id, index):
        """只看不改：这张照片会不会被跳过，要提醒什么。"""
        batch, item = self.get(batch_id), self.get(batch_id).items[index]
        try:
            look, version, filter_settings, raw = self._target_identity(batch, item)
            if batch.operation == "style":
                self._preflight_style(batch, item, version)
                return
            fields = batch.fields if batch.operation == "sync" else ("exposure_amt",)
            color_fields = tuple(field for field in fields if field != "filter")
            sample_filter = _normalized_filter(batch.sample_filter)
            warnings = []
            if batch.operation == "exposure":
                self._check_exposure_version(batch, version)
            elif "filter" in fields:
                if _normalized_filter(filter_settings) != sample_filter:
                    warnings.append("batch.filter_remove" if sample_filter is None else "batch.filter_replace")
                if color_fields and self._color_look_differs(batch, look, raw):
                    warnings.append("batch.look_only_difference")
            elif self._look_differs(batch, look, filter_settings, raw):
                warnings.append("batch.look_difference")
            item.warnings = tuple(warnings)
            if color_fields and not set(color_fields) <= COLOR_SYNC_COMPATIBILITY.get((batch.sample_version, version), frozenset()):
                raise ValueError("batch.incompatible_version")
        except ValueError as error:
            self._fail(item, "failed", str(error), getattr(error, "details", {}))
        except CoreOperationError as error:
            item.status, item.error = "failed", error.error.to_dict()

    def _match_sample(self, batch, item, version):
        if self.sessions.key(item.path) == self.sessions.key(batch.sample_path):
            return
        sample, photo = batch.readings.get(batch.sample_path), batch.readings.get(item.path)
        try:
            if sample is None or photo is None:
                raise ValueError("browser.source_failed")
            item.calibration, notes = match_sample(sample, photo, batch.sample_ui, version, MATCH_ITEMS)
            item.unmatched = {name: note["reason"] for name, note in notes.items() if note["reason"]}
        except ValueError as error:
            item.unmatched = dict.fromkeys(MATCH_ITEMS, str(error))

    def _preflight_style(self, batch, item, version):
        if batch.calibrate:
            self._match_sample(batch, item, version)
        session = self._open_session(item)
        workflow = (self._draft_workflow(batch, item)[0] if session is None
                    else self.core.get_session(session.core_id).unwrap().draft_workflow)
        target = self._styled(batch, item, workflow, session.core_id if session is not None else None)
        if version != batch.sample_version and "color" in parameter_writes(PhotoEdit.of(workflow), target):
            raise ValueError("batch.incompatible_version")

    def _styled(self, batch, item, workflow, session_id, locks=()):
        """这张照片套好风格之后的样子；说明写到 item 上。没打开过的照片没有历史，从它现在的样子算起。"""
        photo = PhotoEdit.of(workflow)
        start = before_style(self.core, session_id, workflow) if session_id is not None else photo
        photo = with_adjustments(photo, {"color": self._unlocked(item, item.calibration, locks)})
        _changes, skipped, target = restyle(photo, start, batch.style["sample"], strength=batch.style["strength"],
                                            preserve=lock_paths(locks), beauty=False)
        hit = {*item.blocked, *(lock_of(entry["field"], locks) for entry in skipped if entry["code"] == "locked")}
        item.blocked = tuple(lock for lock in LOCKS if lock in hit)
        item.limits = tuple(entry for entry in skipped if entry["code"] in ("at_upper_limit", "at_lower_limit"))
        wanted = _normalized_filter(target.filter)
        item.warnings = (() if wanted == _normalized_filter(photo.filter) else
                         ("batch.filter_remove" if wanted is None else "batch.style_filter",))
        return target

    @staticmethod
    def _check_exposure_version(batch, version):
        if batch.sample_version is not None and version != batch.sample_version:
            raise BatchValidationError("batch.exposure_version", version=version, reference=batch.sample_version)

    def apply_item(self, batch_id, index, binding, cancellation):
        if not self.prepare_item(batch_id, index, binding, cancellation):
            return
        batch, item = self.get(batch_id), self.get(batch_id).items[index]
        result = self.core.edit_workflow(item.session_id, item.candidate,
            expected_version=item.before_version, expected_source=item.source,
            expected_tools=batch.tool_generation, cancellation=cancellation,
            label=("ai.batch." if batch.origin == "agent" else "batch.") + batch.operation)
        if not result.success:
            return self.fail_result(item, result) if cancellation.is_cancelled() else self._result_error(item, result)
        self.complete_item(batch_id, index, result.data.current_revision.revision_id)

    def prepare_item(self, batch_id, index, binding, cancellation):
        batch = self.get(batch_id)
        item = batch.items[index]
        if item.status in ("success", "unchanged") or item.after_revision:
            return
        if cancellation.is_cancelled():
            item.status = "cancelled"
            return
        if item.captured_source_hash and binding.file_hash != item.captured_source_hash:
            return self._fail(item, "conflict", "error.source.changed")
        session = self.sessions.get(item.path)
        if item.session_id is None:
            if self.sessions.drafts.for_image(os.path.normpath(item.path)) != item.drafts:
                return self._fail(item, "conflict", "batch.conflict")
            if session is None:
                initial = self.sessions.initial_workflow(item.path, drafts=item.drafts,
                    raw_display_mode=batch.raw_display_mode, non_raw_display_mode=batch.non_raw_display_mode)
                created = self.core.create_bound_session(binding, initial_workflow=initial)
                if not created.success:
                    return self._result_error(item, created)
                adopted = self.sessions.adopt(created.data, path=item.path)
                if not adopted.success:
                    self.core.close_session(created.data.session_id)
                    return self._result_error(item, adopted)
                session = adopted.data
            self._capture_item(item, session)
        current = self.core.get_session(item.session_id)
        if (session is None or session.core_id != item.session_id or not current.success
                or current.data.state_version != item.before_version
                or self.core.source_identity(item.session_id) != item.source
                or binding.file_hash != item.source.file_hash
                or item.before_hash and current.data.draft_workflow.workflow_hash() != item.before_hash
                or batch.operation == "calibration" and not self.calibration_guard(batch_id)):
            return self._fail(item, "conflict", "batch.conflict")
        session.refresh()
        if session.read_only:
            return self._result_error(item, session.read_only_result())
        try:
            if item.candidate is None:
                key = photo_object_key(document_id=current.data.document_id, path=item.path, project_path=session.project_path,
                                       source_hash=item.source.file_hash if item.source else "")
                build = {"style": self._style_candidate, "calibration": self._calibration_candidate}.get(batch.operation, self._candidate)
                item.candidate = build(batch, session, current.data.draft_workflow, item, batch.locks.get(key, ()))
        except ValueError as error:
            return self._fail(item, "failed", str(error), getattr(error, "details", {}))
        return True

    def complete_item(self, batch_id, index, revision):
        batch, item = self.get(batch_id), self.get(batch_id).items[index]
        session = self.sessions.get(item.path)
        item.after_revision = revision
        item.status = "unchanged" if item.after_revision == item.before_revision else "success"
        item.candidate = None
        item.drafts = {}
        session.refresh()
        written = self.sessions.write_drafts(session)
        if written.success:
            item.draft_version = written.data
        else:
            batch.save_state, batch.save_error = "failed", written.error.to_dict()

    def _candidate(self, batch, session, workflow, item, target_locks):
        fields = ("exposure_amt",) if batch.operation == "exposure" else batch.fields
        fields = tuple(self._unlocked(item, dict.fromkeys(fields), target_locks))
        blocked = item.blocked
        color_fields = tuple(name for name in fields if name != "filter")
        # 锁定的项目不写，相应的提醒也不再成立
        dropped = (("batch.filter_replace", "batch.filter_remove") if "filter" in blocked else ()) + (
            ("batch.look_difference", "batch.look_only_difference") if blocked and not color_fields else ())
        item.warnings = tuple(warning for warning in item.warnings if warning not in dropped)
        sample_filter = _normalized_filter(batch.sample_filter)
        filter_changed = (batch.operation == "sync" and "filter" in fields
                          and _normalized_filter(workflow_stages(workflow).get("filter")) != sample_filter)

        sample = batch.sample_ui
        if batch.operation == "exposure" and color_fields:
            original = self._original_color(session, workflow)
            self._check_exposure_version(batch, color_identity(original)[1])
            sample = engine_to_ui(original)
            value = sample["exposure_amt"] + batch.delta
            if not -300 <= value <= 300:
                raise BatchValidationError("batch.ev_range", before=f"{sample['exposure_amt'] / 100:+.2f}",
                                             proposed=f"{value / 100:+.2f}")
            sample["exposure_amt"] = value
        return self._write(batch, session, workflow, sample, color_fields, sample_filter if filter_changed else False)

    def _calibration_candidate(self, batch, session, workflow, item, target_locks):
        return self.calibration_workflow(workflow, self._unlocked(item, item.calibration, target_locks))

    @staticmethod
    def _unlocked(item, values, locks):
        """去掉被锁定的项目，并记到 item 上。"""
        hit = {lock_of(name, locks) for name in values}
        item.blocked = tuple(lock for lock in LOCKS if lock in hit)
        return {name: value for name, value in values.items() if lock_of(name, locks) is None}

    def _style_candidate(self, batch, session, workflow, item, target_locks):
        target = self._styled(batch, item, workflow, session.core_id, target_locks)
        now = engine_to_ui(self._original_color(session, workflow))
        fields = tuple(name for name in COLOR_SYNC_FIELDS
                       if sync_field_values(now, (name,)) != sync_field_values(target.color, (name,)))
        wanted = _normalized_filter(target.filter)
        filter_changed = _normalized_filter(workflow_stages(workflow).get("filter")) != wanted
        return self._write(batch, session, workflow, {**now, **target.color}, fields, wanted if filter_changed else False)

    def _original_color(self, session, workflow):
        node = next((node for node in workflow.nodes if self._is_color(node)), None)
        if node is None:
            return ui_to_engine(session.baseline_stage("color_adjust"))
        return node.params["settings"] if node.node_type == "tool" else node.params

    def _write(self, batch, session, workflow, sample, color_fields, new_filter):
        """把 sample 的 color_fields 和滤镜写进照片的工作流；new_filter 为 False 时不动滤镜，None 是去掉滤镜。"""
        color_node = next((node for node in workflow.nodes if self._is_color(node)), None)
        filter_changed = new_filter is not False
        color_changed, settings = False, None
        if color_fields:
            original = self._original_color(session, workflow)
            settings = sync_color_settings(original, copy.deepcopy(sample), color_fields, sample_version=batch.sample_version)
            color_changed = sync_field_values(engine_to_ui(original), color_fields) != sync_field_values(sample, color_fields)

        if not filter_changed and not color_changed:
            return workflow
        adding_color = color_changed and color_node is None
        if filter_changed or adding_color:
            projection = session.detached()
            restore_workflow(projection, workflow)
            if filter_changed:
                projection.set_stage("filter", copy.deepcopy(new_filter or {}))
            if adding_color:
                projection.color_params = engine_to_ui(settings)
            workflow = to_workflow(projection)
        if adding_color or not color_changed:
            return workflow
        nodes = []
        for node in workflow.nodes:
            if not self._is_color(node):
                nodes.append(node)
                continue
            params = {**copy.deepcopy(node.params), "settings": settings} if node.node_type == "tool" else settings
            nodes.append(WorkflowNode(node.node_id, node.node_type, params, inputs=node.inputs, version=node.version))
        return WorkflowGraph(nodes=tuple(nodes), edges=workflow.edges, schema_version=workflow.schema_version)

    @staticmethod
    def _is_color(node):
        return node.node_type == "color_adjust" or node.node_type == "tool" and node.params.get("tool_id") == "color_adjust"

    @staticmethod
    def _fail(item, status, key, details=None):
        item.status, item.error = status, {"code": status.upper(), "message_key": key, "details": details or {}}

    def _result_error(self, item, result):
        item.status = "conflict" if result.error.code in ("CANCELLED", "STALE_CANDIDATE", "SOURCE_CHANGED") else "failed"
        item.error = result.error.to_dict()

    def fail_result(self, item, result):
        self._result_error(item, result)
        if result.error.code == "CANCELLED":
            item.status = "cancelled"

    def restore_item(self, batch_id, index, redo, cancellation):
        batch, item = self.get(batch_id), self.get(batch_id).items[index]
        if item.status != "success":
            return
        current = self.core.get_session(item.session_id)
        expected = item.before_revision if redo else item.after_revision
        target = item.after_revision if redo else item.before_revision
        if current.success and current.data.current_revision.revision_id == target:
            item.undone, item.error = not redo, None
            return
        if (not current.success or current.data.current_revision.revision_id != expected
                or self.core.source_identity(item.session_id) != item.source
                or not self.core.image_sources.matches_file(item.source)):
            item.error = {"code": "CONFLICT", "message_key": "batch.conflict", "details": {}}
            return
        restored = self.core.checkout(item.session_id, target, expected_state=current.data.state_version,
                                       cancellation=cancellation, keep_redo_path=not redo)
        if not restored.success:
            item.error = restored.error.to_dict()
            return
        item.undone, item.error = not redo, None
        refreshed = self.sessions.refresh(item.session_id)
        if refreshed.success:
            item.draft_version = self.sessions.drafts.version
        else:
            batch.save_state, batch.save_error = "failed", refreshed.error.to_dict()

    def summary(self, batch_id, *, offset=0, limit=50):
        batch = self.get(batch_id)
        counts = {status: sum(item.status == status for item in batch.items)
                  for status in ("pending", "preparing", "success", "unchanged", "conflict", "failed", "cancelled", "skipped")}
        items = []
        for item in batch.items[offset:offset + limit]:
            current = self.core.get_session(item.session_id) if item.session_id else None
            revision = current.data.current_revision.revision_id if current is not None and current.success else ""
            history = ("untouched" if not item.after_revision else "unavailable" if not revision
                       else "applied" if revision == item.after_revision
                       else "undone" if revision == item.before_revision else "changed")
            if item.source is not None and not self.core.image_sources.matches_file(item.source):
                history = "unavailable"
            items.append({"name": os.path.basename(item.path), "status": item.status, "error": item.error,
                          "before_revision": item.before_revision, "after_revision": item.after_revision,
                          "history": history, "warnings": list(item.warnings), "blocked": list(item.blocked),
                          "limits": [dict(entry) for entry in item.limits], "unmatched": dict(item.unmatched),
                          "calibration": {name: value for name, value in item.calibration.items()
                                          if lock_of(name, item.blocked) is None},
                          "photo": batch.id + ":" + str(offset + len(items))})
        return {"batch": batch.id, "operation": batch.operation, "total": len(batch.items), "counts": counts,
                "expired": batch.expired, "checked": batch.checked, "progress": batch.progress,
                "style": {key: batch.style[key] for key in ("name", "strength", "notes")} if batch.style else None,
                "reference_version": batch.sample_version if batch.operation == "exposure" else None,
                "active": batch.active, "started": batch.started, "save_state": batch.save_state, "save_error": batch.save_error,
                "sample_name": batch.sample_name, "offset": offset, "items": items,
                "has_more": offset + limit < len(batch.items), "runtime_only": True}

    def batches(self):
        return tuple(self._batches)

    def add_calibration(self, items, sample_name, *, raw_mode, image_mode, origin="manual", locks=None):
        batch = PhotoBatch(uuid.uuid4().hex, "calibration", tuple(items), {}, 0, sample_name,
                           origin=origin, tool_generation=self.core.tools.generation, locks=self._lock_snapshot(locks),
                           raw_display_mode=raw_mode, non_raw_display_mode=image_mode)
        self._batches[batch.id] = batch
        return batch.id

    def calibration_workflow(self, workflow, updates):
        if not updates:
            return workflow
        node = next((node for node in workflow.nodes if self._is_color(node)), None)
        original = (node.params["settings"] if node.node_type == "tool" else node.params
                    ) if node is not None else baseline_color_settings(workflow)
        sample = {**engine_to_ui(original), **updates}
        settings = sync_color_settings(original, sample, tuple(updates), sample_version=color_identity(sample, ui=True)[1])
        if node is None:
            return self.sessions.workflow_from_drafts(workflow, {"color_adjust": engine_to_ui(settings)})
        params = {**copy.deepcopy(node.params), "settings": settings} if node.node_type == "tool" else settings
        nodes = tuple(WorkflowNode(value.node_id, value.node_type, params, inputs=value.inputs, version=value.version)
                      if value.node_id == node.node_id else value for value in workflow.nodes)
        return WorkflowGraph(nodes=nodes, edges=workflow.edges, schema_version=workflow.schema_version)

    def selection_paths(self, scope, range_kind):
        context = self._contexts.get(scope)
        if context is None:
            raise ValueError("batch.scope_expired")
        selection = context["selection"]
        if range_kind == "current":
            return (selection.active,) if selection.active else ()
        if range_kind not in ("selected", "filtered"):
            raise ValueError("batch.invalid_fields")
        return selection.selected if range_kind == "selected" else selection.filtered

    def paths(self, batch_id):
        return tuple(item.path for item in self.get(batch_id).items)

    def has_photo(self, path):
        key = self.sessions.key(path)
        return any(item.after_revision and self.sessions.key(item.path) == key
                   for batch in self._batches.values() for item in batch.items)

    def retry_draft(self, batch_id, index):
        batch, item = self.get(batch_id), self.get(batch_id).items[index]
        if item.after_revision and item.draft_version is None:
            result = self.sessions.refresh(item.session_id)
            if result.success:
                item.draft_version = self.sessions.drafts.version
            else:
                batch.save_state, batch.save_error = "failed", result.error.to_dict()

    def photo_session(self, reference):
        identity, index = reference.rsplit(":", 1)
        if index == "sample":
            context = self._contexts.get(identity)
            session = self.sessions.get(context["selection"].active) if context is not None else None
            if session is not None and session.core_id != context["sample_session"]:
                session = None
        else:
            batch = self.get(identity)
            position = int(index)
            if not 0 <= position < len(batch.items):
                raise ValueError("batch.expired")
            item = batch.items[position]
            session = self.sessions.get(item.path)
            if session is not None and item.session_id and session.core_id != item.session_id:
                session = None
        if session is None:
            raise ValueError("batch.expired")
        return session

    def photo_snapshot(self, reference):
        session = self.photo_session(reference)
        session.refresh()
        state = self.core.get_session(session.core_id).unwrap()
        return state, session.snapshot(), session.project_path

    def sample_filter(self, scope):
        context = self._contexts.get(scope)
        if context is None:
            raise ValueError("batch.scope_expired")
        info = FILTER.describe(context["sample_filter"]) if context["sample_snapshot"] else None
        if info is not None and info["builtin"]:
            from ..i18n.translation_service import tr
            info["name"] = tr(info["name"])
        return info

    def sample_values(self, scope, *, offset=0, limit=20):
        context = self._contexts.get(scope)
        if context is None:
            raise ValueError("batch.scope_expired")
        if not context["sample_snapshot"]:
            return []
        fields = COLOR_SYNC_FIELDS[offset:offset + limit]
        values = sync_field_values(context["sample_ui"], fields)
        return [{"field": field, "value": value} for field, value in zip(fields, values)]
