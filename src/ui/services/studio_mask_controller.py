from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer

from resources.styles.theme_variables import CANVAS_TOOLBAR_HEIGHT, CANVAS_TOOLBAR_MARGIN
from ...application.local_mask_service import MaskGesture, upgrade_color_masks
from ...application.result_types import CoreOperationError, ErrorCode
from ...core.contracts.preview import PreviewTarget
from ..adapters.studio_adapter import to_workflow
from ..widgets.message_dialog import show_confirm
from .background_operation import run_background, start_background

logger = logging.getLogger(__name__)


class StudioMaskController(QObject):
    """编辑工作区里的局部蒙版：画布上的手势、区域识别、工具条，以及各张照片的蒙版界面状态。"""

    def __init__(self, studio):
        super().__init__(studio)
        self._studio = studio
        self.gesture = None
        self.candidate = None  # 拖动途中还没有写入的参数
        self.commit_stamp = None  # 手势写入时要求会话仍是它开始时的那一份
        self.needs_base = False  # 手势取消后，画面还没有换回已写入的参数
        self._generation = None
        self._tool_bar = None
        self._ui_states = {}
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush_preview)

    def connect_panel(self, panel):
        panel.mask_mode_changed.connect(lambda _mode, pnl=panel: self._on_mode_changed(pnl))
        panel.mask_ui_changed.connect(lambda pnl=panel: self.save_ui(pnl))
        panel.mask_create_requested.connect(lambda kind, pnl=panel: self._on_create(pnl, kind))
        panel.mask_upgrade_requested.connect(lambda pnl=panel: self._upgrade(pnl))
        panel.mask_gesture_started.connect(lambda mask, pnl=panel: self._begin_gesture(pnl, mask))
        panel.mask_gesture_changed.connect(lambda mask, pnl=panel: self._change_gesture(pnl, mask))
        panel.mask_gesture_finished.connect(lambda mask, pnl=panel: self._finish_gesture(pnl, mask))
        panel.mask_gesture_cancelled.connect(self.cancel_gesture)
        panel.mask_tool_started.connect(lambda kind, op, pnl=panel: self._show_tool(pnl, kind, op))
        panel.mask_tool_finished.connect(self._hide_tool)
        panel.mask_generation_cancel_requested.connect(self.cancel_generation)

    def active_panel(self):
        studio = self._studio
        panel = studio._tool_panels.get("color_adjust")
        if (panel is not None and studio.session is not None and studio._active_tool_id == "color_adjust"
                and studio.adjusting and panel.mask_mode
                and not studio.session.read_only and studio._panel_sessions.get("color_adjust") is studio.session):
            return panel
        return None

    def node_id(self):
        if self._studio.session is None:
            return "color"
        node = self._studio.session.stage_node("color_adjust")
        return node.node_id if node is not None else "color"

    def _ui_key(self):
        return self._studio._current_path, self.node_id()

    def save_ui(self, panel):
        studio = self._studio
        if studio.session is not None and studio._panel_sessions.get("color_adjust") is studio.session:
            self._ui_states[self._ui_key()] = panel.mask_ui_state()

    def restore_ui(self, panel):
        panel.restore_mask_ui(self._ui_states.get(self._ui_key(), (False, None, False)))

    def _on_mode_changed(self, panel):
        studio = self._studio
        if studio._restoring or studio._panel_sessions.get("color_adjust") is not studio.session:
            return
        self.save_ui(panel)
        studio.stop_preview()
        studio._bind_overlay(panel)
        studio._schedule_pipeline_render()

    def _on_create(self, panel, kind):
        if panel is not self.active_panel():
            return
        if panel.parameters.get("process_version") != 4:
            self._upgrade(panel)
            return
        requested_kind = kind if isinstance(kind, str) else kind["kind"]
        if requested_kind in ("subject", "background", "skin", "eyes", "lips"):
            self._generate_component(panel, kind)
            return
        panel.begin_mask_creation(kind)

    def _generate_component(self, panel, request):
        """在后台识别一块区域；识别期间面板里显示进度与取消，照片仍可查看。"""
        from ...application.mask_generation import MaskGenerationTask
        studio = self._studio
        if studio._commit_busy or studio._image_loading or studio._comparing or studio.session is None:
            return
        spec = panel.mask_creation_spec(request)
        if spec is None:
            return
        panel.end_edit_group()
        panel.mask_overlay.cancel_interaction()
        self.cancel_gesture(resume=False)
        self.cancel_generation()
        try:
            node_id = self.node_id()
            workflow = to_workflow(studio.session.detached(), preview_target=PreviewTarget.after_node(node_id))
            task = MaskGenerationTask.create(studio.core, studio.session.core_id, node_id,
                panel.mask_reference_size, spec["kind"], spec["name"], spec["operation"], panel.mask_model_token(spec["kind"]),
                workflow=workflow, expected_version=studio.session.state_version)
        except CoreOperationError as error:
            if error.error.code != ErrorCode.CANCELLED:
                studio._toast(studio._tr(error.error.message_key))
            return
        except (ValueError, OSError) as error:
            studio._toast(studio._tr(str(error)))
            return
        self._generation = task
        panel.set_mask_busy(("background" if spec["fill"] else spec["kind"],
                             spec["parent"]["id"] if spec["parent"] is not None else None))
        start_background(task, lambda value, error: self._finish_generation(panel, task, spec, value, error),
                         cancellation=task.cancellation)

    def _finish_generation(self, panel, task, spec, value, error):
        studio = self._studio
        if self._generation is not task:
            return
        self._generation = None
        if studio._tool_panels.get("color_adjust") is panel:
            panel.set_mask_busy(None)
        if task.cancellation.is_cancelled() or panel is not self.active_panel():
            return
        if error is not None:
            if not isinstance(error, CoreOperationError):
                logger.error("蒙版区域识别失败", exc_info=(type(error), error, error.__traceback__))
            elif error.error.code == ErrorCode.CANCELLED:
                studio._toast(studio._tr("mask.generation_stale"))
                return
            studio._toast(studio._tr(error.error.message_key if isinstance(error, CoreOperationError) else "mask.generation_failed"))
            return
        if not value.success:
            # 不是用户取消的中止：识别期间照片或编辑有变化，旧结果不再写入
            studio._toast(studio._tr("mask.generation_stale" if value.error.code == ErrorCode.CANCELLED else value.error.message_key))
            return
        if not task.is_current():
            studio._toast(studio._tr("mask.generation_stale"))
            return
        panel.apply_generated_component(value.data, spec, task)
        self.save_ui(panel)

    def cancel_generation(self):
        task, self._generation = self._generation, None
        if task is None:
            return
        task.cancellation.cancel()
        panel = self._studio._tool_panels.get("color_adjust")
        if panel is not None:
            panel.set_mask_busy(None)

    def _show_tool(self, panel, kind, operation):
        """画布下沿的蒙版工具条：画笔时调大小、硬度与不透明度，渐变时给出提示。"""
        studio = self._studio
        if self._tool_bar is None:
            from ..widgets.bottom_dock import BottomDock
            from ..widgets.mask_tool_bar import MaskToolBar
            self._tool_bar = MaskToolBar(studio._tr, studio.scroll_area)
            self._tool_bar.hide()
            self._tool_bar.settings_edited.connect(self._on_brush_edited)
            self._tool_bar.finish_requested.connect(self._finish_tool)
            BottomDock(self._tool_bar, 2 * CANVAS_TOOLBAR_MARGIN + CANVAS_TOOLBAR_HEIGHT).attach(studio.scroll_area)
        self._tool_bar.show_tool(kind, operation, panel.brush_settings())

    def _hide_tool(self):
        if self._tool_bar is not None:
            self._tool_bar.hide()

    def _on_brush_edited(self, settings):
        panel = self._studio._tool_panels.get("color_adjust")
        if panel is not None:
            panel.set_brush_settings(settings)

    def _finish_tool(self):
        panel = self._studio._tool_panels.get("color_adjust")
        if panel is not None:
            panel.mask_overlay.cancel_interaction()
        self._hide_tool()

    def _token(self):
        studio, gesture = self._studio, self.gesture
        return (studio.session.core_id, studio.session.state_version, studio.core.tools.generation,
                studio.core.source_identity(studio.session.core_id), studio._preview_target,
                gesture.identity if gesture is not None else None, gesture.generation if gesture is not None else 0)

    def _begin_gesture(self, panel, mask):
        studio = self._studio
        if panel is not self.active_panel() or studio._commit_busy or studio._image_loading or studio._comparing:
            panel.mask_overlay.cancel_interaction()
            return
        panel.end_edit_group()
        studio._invalidate_detail()
        self.gesture = MaskGesture.begin(studio.session.core_id, studio.session.state_version,
            studio.core.tools.generation, studio.core.source_identity(studio.session.core_id), panel.parameters)
        try:
            self.candidate = self.gesture.update(mask)
        except ValueError as error:
            studio._toast(studio._tr(str(error)))
            self.cancel_gesture()
            return
        panel.set_mask_preview(self.candidate, self._token())

    def _change_gesture(self, panel, mask):
        if self.gesture is None or panel is not self.active_panel():
            return
        self._studio._invalidate_detail()
        try:
            self.candidate = self.gesture.update(mask)
        except ValueError:
            return
        panel.set_mask_preview(self.candidate, self._token())
        if not self._timer.isActive():
            self._timer.start(100)

    def _flush_preview(self):
        if self.gesture is None or self.candidate is None:
            return
        if self._studio._preview_queue.active is not None:
            self._timer.start(16)
            return
        self._studio._schedule_pipeline_render()

    def _finish_gesture(self, panel, mask):
        studio, gesture = self._studio, self.gesture
        if gesture is None or panel is not self.active_panel():
            self.cancel_gesture()
            return
        valid = gesture.matches(studio.session.core_id, studio.session.state_version, studio.core.tools.generation,
                                studio.core.source_identity(studio.session.core_id)) and studio.core.image_sources.matches_file(gesture.source_identity)
        try:
            params = gesture.update(mask) if valid else None
        except ValueError:
            params = None
        self.gesture, self.candidate = None, None
        self._timer.stop()
        studio._preview_queue.cancel()
        if params is not None:
            self.commit_stamp = gesture.state_version, gesture.tool_generation, gesture.source_identity
            try:
                if not panel.apply_mask_candidate(params, mask["id"], component=panel.mask_overlay.selected_component):
                    studio._schedule_pipeline_render()
            finally:
                self.commit_stamp = None
            self.save_ui(panel)
        else:
            panel.set_mask_preview(None)
            studio._schedule_pipeline_render()

    def cancel_gesture(self, *, resume=True):
        studio = self._studio
        panel = studio._tool_panels.get("color_adjust")
        active = self.gesture is not None
        self.gesture, self.candidate = None, None
        self._timer.stop()
        if panel is not None:
            # 只停下拖到一半的这一下：参数一变就会到这里，连续涂抹不因此结束
            panel.mask_overlay.cancel_drag()
            panel.set_mask_preview(None)
            self.save_ui(panel)
        if active:
            self.needs_base = True
            studio._preview_queue.cancel()
            if resume and studio.session is not None and not studio._image_loading:
                QTimer.singleShot(0, studio, studio._schedule_pipeline_render)

    def _upgrade(self, panel):
        studio = self._studio
        if panel is not self.active_panel() or studio._commit_busy or studio._image_loading:
            return
        version = panel.parameters.get("process_version", 2)
        message = studio._tr("mask.upgrade_confirm_components" if version == 3 else "mask.upgrade_confirm_v1" if version == 1 else "mask.upgrade_confirm")
        if not show_confirm(studio, studio._tr("mask.upgrade"), message, default_yes=False):
            return
        session_id, state_version, node_id = studio.session.core_id, studio.session.state_version, self.node_id()
        reference_size = panel.mask_reference_size
        studio.stop_preview()
        result = run_background(studio, lambda cancellation: upgrade_color_masks(
            studio.core, session_id, node_id, reference_size, expected_version=state_version, cancellation=cancellation),
            label=studio._tr("mask.upgrade"))
        if not result.success:
            studio._show_core_error(result)
            studio._schedule_pipeline_render()
            return
        if studio.session is not None and studio.session.core_id == session_id:
            studio.session.refresh()
            studio._sync_panels_from_session()
            studio._persist_draft()
            studio._schedule_pipeline_render()

    def update_context(self, request=None, frame=None):
        studio = self._studio
        panel = self.active_panel()
        if panel is None:
            return
        ready = (request is not None and frame is not None and not studio._comparing
                 and request.context.preview_target == studio._preview_target and studio._accept_preview(request))
        reference = (frame.full_size or frame.reference_size) if ready else panel.mask_reference_size
        engine_params = None
        message = "mask.preparing"
        upgrade = panel.parameters.get("process_version") != 4
        if ready:
            node = next((node for node in request.session.workflow.nodes if node.node_id == studio._preview_target.node_id), None)
            if node is not None:
                engine_params = node.params["settings"] if node.node_type == "tool" else node.params
            if upgrade:
                message = "mask.legacy_components" if panel.parameters.get("process_version") == 3 else "mask.legacy"
            else:
                complete = studio.session.render_snapshot().workflow
                visible = {node.node_id for node in request.session.workflow.nodes}
                hidden = [node for node in complete.nodes if node.node_id not in visible]
                crop = any(node.node_type == "crop" or node.params.get("tool_id") == "crop" for node in hidden)
                message = ("mask.stage_crop" if crop else "mask.stage_hidden") if hidden else ""
        panel.set_mask_context(self._token(), reference, ready=ready, message=message, upgrade=upgrade,
                               engine_params=engine_params)
        if ready and studio._pending_stage_view:
            state = studio._stage_views.get((studio.session.core_id, studio._preview_target))
            studio.viewer.restore_view_state(state)
            studio._pending_stage_view = False
