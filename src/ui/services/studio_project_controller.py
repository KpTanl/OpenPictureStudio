from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, Slot
from PySide6.QtWidgets import QFileDialog

from ...application.edit_sessions import STAGE_SPECS
from ...application.result_types import CoreResult, ErrorCode
from ...application.services import ExportRequest
from ...core.contracts import WorkflowGraph
from ..adapters.studio_adapter import StudioSession
from ..dialogs.apply_target_dialog import ApplyTarget
from ..widgets.message_dialog import show_confirm, show_error
from ..widgets.progress_dialog import ProgressDialog
from .export_task import ExportTask
from .project_task_runner import ProjectTaskRunner


class StudioProjectController(QObject):
    """编辑工作区的项目文件与输出：打开、保存、重新检查工具、退出前保存，以及导出图片和应用到照片。"""

    def __init__(self, studio):
        super().__init__(studio)
        self._studio = studio
        self._runner = ProjectTaskRunner(studio.core, self)
        self._runner.finished.connect(self._on_finished)
        studio.destroyed.connect(self._runner.shutdown)
        self._request = None
        self._origin = None
        self._progress = None
        self._exit_save_callback = None
        self._exit_save_snapshots = ()
        self._exit_save_pending = []
        self._output_generation = 0
        self._output_tasks = {}
        self._output_context = None
        self._output_progress = None
        self._output_pool = QThreadPool(self)
        self._output_pool.setMaxThreadCount(1)

    def open_project(self):
        studio = self._studio
        if studio._commit_busy or self._exit_save_callback is not None:
            return
        path, _ = QFileDialog.getOpenFileName(studio, studio._tr("studio.project_open", "Open Project"),
                                             "", "OPS Project (*.opsproj)")
        if not path:
            return
        self._start_open(path)

    def _start_open(self, path, source_path=None):
        studio = self._studio
        if studio._browse_source_cancel is not None:
            studio._browse_source_cancel()
        self.cancel(force=True, resume=False)
        if studio._source_load_cancel is not None:
            studio._source_load_cancel()
        studio.stop_preview()
        studio._detail_resources.release_source()
        studio.assistant_panel.invalidate()
        state = studio.core.get_session(studio.session.core_id).data if studio.session else None
        self._origin = studio._current_path
        self._request = self._runner.submit(
            "open", path, session_id=state.session_id if state else None,
            source_id=state.active_source.source_id if state else None,
            state_version=state.state_version if state else None, source_path=source_path,
        )
        self._show_progress("open")

    def _open_context_current(self, request):
        studio = self._studio
        if studio._current_path != self._origin:
            return False
        if request.session_id is None:
            return studio.session is None
        if studio.session is None or studio.session.core_id != request.session_id:
            return False
        state = studio.core.get_session(request.session_id)
        return (state.success and state.data.state_version == request.state_version
                and state.data.active_source.source_id == request.source_id)

    def _attach(self, path, project):
        studio = self._studio
        try:
            session = StudioSession(studio.core, project)
        except ValueError:
            studio.core.close_session(project.session_id)
            show_error(studio, studio._tr("studio.error_title", "Editing failed"),
                       studio._tr("studio.unsupported_workflow", "This project cannot be edited with the current tool panels."))
            return
        source = os.path.normpath(session.image_path)
        previous = studio.edit_sessions.get(source)
        if previous and previous.has_unsaved_changes():
            if not show_confirm(studio, studio._tr("studio.unsaved_title", "Unsaved changes"),
                              studio._tr("studio.replace_project", "Discard current edits for this photo and open the project?"),
                              yes_text=studio._tr("assistant.discard", "Discard"),
                              no_text=studio._tr("studio.keep_editing", "Keep editing"), default_yes=False):
                studio.core.close_session(session.core_id)
                return
        session.project_path = path
        session.saved_hash = project.draft_workflow.workflow_hash()
        session.saved_version = project.state_version
        if studio._browse_source_request is None or not os.path.isfile(source):
            studio.core.close_session(session.core_id)
            studio._show_core_error(CoreResult.fail(ErrorCode.INTERNAL_ERROR, "studio.project_failed"))
            return
        studio.release_preview_source()
        studio.edit_sessions.attach(session)
        studio._browse_source_request(source)
        studio._window.switch_to_studio()
        studio._update_actions_state()

    def recheck_tools(self):
        studio = self._studio
        if not studio.session or studio._commit_busy or self._exit_save_callback is not None:
            return
        self.cancel(force=True)
        studio.stop_preview()
        studio.assistant_panel.invalidate()
        state = studio.core.get_session(studio.session.core_id)
        if not state.success:
            studio._show_core_error(state)
            return
        self._request = self._runner.submit(
            "check", studio._current_path, session_id=state.data.session_id,
            source_id=state.data.active_source.source_id, state_version=state.data.state_version,
        )
        self._show_progress("check")

    def save_project(self, save_as=False):
        studio = self._studio
        if not studio.session or studio._commit_busy or self._exit_save_callback is not None:
            return
        if not studio._parameters_ready():
            studio._toast(studio._tr("tool.preparing"))
            return
        path = studio.session.project_path
        if save_as or not path:
            path, _ = QFileDialog.getSaveFileName(studio, studio._tr("studio.project_save", "Save Project"),
                path or str(Path(studio._current_path).with_suffix(".opsproj")), "OPS Project (*.opsproj)")
            if not path:
                return
            if not path.lower().endswith(".opsproj"):
                path += ".opsproj"
        self.cancel(force=True)
        captured = studio.core.capture_project_save(studio.session.core_id, path)
        if not captured.success:
            studio._show_core_error(captured)
            return
        self._start_save(captured.data)

    def _start_save(self, snapshot, *, purpose="save"):
        self._studio.assistant_panel.invalidate()
        self._origin = self._studio._current_path
        self._request = self._runner.submit(
            purpose, snapshot.path, snapshot=snapshot, session_id=snapshot.session_id,
            source_id=snapshot.source_id, state_version=snapshot.state_version,
        )
        self._show_progress("save")

    def _show_progress(self, purpose):
        studio = self._studio
        self._close_progress()
        key = {"open": "studio.project_opening", "check": "studio.project_checking"}.get(purpose, "studio.project_saving")
        title = {"open": "studio.project_open", "check": "studio.tools_recheck"}.get(purpose, "studio.project_save")
        progress = ProgressDialog(studio, title=studio._tr(title), text=studio._tr(key), modal=False)
        progress.cancelled.connect(self.cancel)
        self._progress = progress
        progress.show()

    def _close_progress(self):
        if self._progress is not None:
            self._progress.cancelled.disconnect(self.cancel)
            self._progress.finish()
            self._progress.deleteLater()
            self._progress = None

    def cancel(self, *, force=False, resume=True):
        request = self._request
        if request is None and self._exit_save_callback is None:
            return
        if request is not None and not request.cancellation.cancel() and not force:
            return
        self._runner.cancel()
        self._request = None
        self._origin = None
        self._close_progress()
        if self._exit_save_callback is not None:
            self._finish_exit_save(False)
        if resume:
            self._resume_preview()

    def cancel_outdated(self, session_id, state_version):
        """照片又有了新的编辑：停下还在处理旧内容的项目任务。"""
        request = self._request
        if request is not None and request.session_id == session_id and request.state_version != state_version:
            self.cancel(force=True)

    def shutdown(self):
        self.cancel(force=True, resume=False)
        self._runner.shutdown()

    def _resume_preview(self):
        studio = self._studio
        if studio._image_loading and studio._source_load_request is not None:
            studio._source_load_request(studio._window.manager.current_path)
        else:
            studio._schedule_pipeline_render()

    @Slot(object, object)
    def _on_finished(self, request, result):
        studio = self._studio
        if self._request is not request:
            if request.purpose == "open" and result.success:
                studio.core.close_session(result.data.session_id)
            elif request.purpose in ("save", "exit_save") and result.success:
                self._record_save(request, result)
            return
        context_current = request.purpose != "open" or self._open_context_current(request)
        self._request = None
        self._origin = None
        self._close_progress()
        if not context_current:
            if result.success:
                studio.core.close_session(result.data.session_id)
            self._resume_preview()
            return
        if not result.success:
            if (request.purpose == "open" and request.source_path is None
                    and result.error.code in ("SOURCE_NOT_FOUND", "SOURCE_CHANGED")):
                source, _ = QFileDialog.getOpenFileName(studio, studio._tr("studio.relocate_source", "Locate original photo"))
                if source:
                    self._start_open(request.path, source)
                    return
            if result.error.code == "CANCELLED":
                studio._toast(studio._tr("error.cancelled"))
            else:
                studio._show_core_error(result)
            if request.purpose == "exit_save":
                self._finish_exit_save(False)
            self._resume_preview()
            return
        if request.purpose == "check":
            state = studio.core.get_session(request.session_id)
            if (studio.session is not None and studio.session.core_id == request.session_id and state.success
                    and state.data.state_version == request.state_version
                    and state.data.active_source.source_id == request.source_id):
                studio.session.refresh()
                studio.load_image_path(studio._current_path)
            return
        if request.purpose == "open":
            self._attach(request.path, result.data)
            self._resume_preview()
            return
        recorded = self._record_save(request, result)
        studio._update_actions_state()
        studio._toast(studio._tr("studio.project_saved", "Project saved"))
        if request.purpose == "exit_save":
            if not recorded:
                self._finish_exit_save(False)
            elif self._exit_save_pending:
                self._start_save(self._exit_save_pending.pop(0), purpose="exit_save")
            else:
                self._finish_exit_save(True)

    def _record_save(self, request, result):
        studio = self._studio
        snapshot = request.snapshot
        saved = studio.core.get_project_saved_state(snapshot.session_id)
        if not saved.success or saved.data is None:
            return False
        state = saved.data
        if (os.path.normcase(state["path"]) != os.path.normcase(result.data)
                or state["state_version"] != snapshot.state_version or state["source_id"] != snapshot.source_id):
            return False
        session = next((item for item in studio.edit_sessions.sessions() if item.core_id == snapshot.session_id), None)
        if session is None:
            return False
        session.project_path = state["path"]
        session.saved_hash = WorkflowGraph.from_dict(snapshot.document.draft).workflow_hash()
        session.source_relocated = False
        session.saved_version = state["state_version"]
        if studio.session is session:
            studio._update_actions_state()
        return True

    @property
    def saving_for_exit(self):
        return self._exit_save_callback is not None

    def save_for_exit(self, callback):
        studio = self._studio
        self.cancel(force=True)
        snapshots = []
        for session in studio.edit_sessions.sessions():
            if session.project_path and session.has_unsaved_changes():
                captured = studio.core.capture_project_save(session.core_id, session.project_path)
                if not captured.success:
                    studio._show_core_error(captured)
                    callback(False)
                    return True
                snapshots.append(captured.data)
        if not snapshots:
            return False
        self._exit_save_callback = callback
        self._exit_save_snapshots = tuple(snapshots)
        self._exit_save_pending = snapshots[1:]
        self._start_save(snapshots[0], purpose="exit_save")
        return True

    def _finish_exit_save(self, success):
        studio = self._studio
        if success:
            for snapshot in self._exit_save_snapshots:
                state = studio.core.get_session(snapshot.session_id)
                if not state.success or state.data.state_version != snapshot.state_version:
                    success = False
                    studio._toast(studio._tr("error.cancelled"))
                    break
        callback, self._exit_save_callback = self._exit_save_callback, None
        self._exit_save_snapshots = ()
        self._exit_save_pending = []
        if callback is not None:
            callback(success)

    @property
    def exporting(self):
        return self._output_context is not None

    def export_image(self):
        studio = self._studio
        if not studio.session or studio._commit_busy:
            return
        if not studio._parameters_ready():
            studio._toast(studio._tr("tool.preparing"))
            return
        path, selected = QFileDialog.getSaveFileName(studio, studio._tr("studio.project_export", "Export Image"),
            str(Path(studio._current_path).with_name(Path(studio._current_path).stem + "-edited.png")),
            "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp);;TIFF (*.tiff)")
        if not path:
            return
        if not Path(path).suffix:
            path += {"JPEG": ".jpg", "WebP": ".webp", "TIFF": ".tiff"}.get(selected.split(" ")[0], ".png")
        self._start_output(ExportRequest(path, overwrite=True))

    def apply_changes(self) -> None:
        """全尺寸高质量运行流水线，叠加一次性工具，按用户选择保存。"""
        studio = self._studio
        if not studio.session or studio.session.read_only or not studio._current_path or studio._commit_busy:
            return
        if not studio._parameters_ready():
            studio._toast(studio._tr("tool.preparing"))
            return
        if studio._active_tool_id == "grid_crop":
            studio._tool_panels["grid_crop"].export_tiles()
            return

        if studio.session.project_path:
            self.export_image()
            return

        studio.assistant_panel.invalidate()
        if not studio.is_dirty() and not studio.session.render_snapshot().workflow.nodes:
            # 没有实质性修改，直接返回
            studio.back_requested.emit()
            return

        target = studio._apply_service.ask_target()
        if target == ApplyTarget.CANCEL:
            return

        old_path = studio._current_path
        extension = Path(old_path).suffix.lower()
        from ...core.raw_loader import is_raw_file
        default_ext = ".tiff" if extension in (".tif", ".tiff") or is_raw_file(old_path) else ".png"
        final_path = studio._apply_service.resolve_target(target, old_path, default_ext=default_ext)
        if final_path:
            self._start_output(ExportRequest(final_path, overwrite=True), apply=True)

    def _complete_apply(self, old_path, final_path):
        studio = self._studio
        store = getattr(studio._window, "_edit_state_store", None)
        if store:
            for tool_id, spec in STAGE_SPECS.items():
                params = getattr(studio.session, spec.attribute)
                if not spec.is_default(params):
                    store.commit(old_path, final_path, tool_id, params)
            for tool_id, params in studio.session.tool_params.items():
                store.commit(old_path, final_path, tool_id, params)
            store.clear_path(old_path)
            store.clear_path(final_path)
        for path in {old_path, os.path.normpath(final_path)}:
            studio.edit_sessions.close(path)
        studio.load_image_path(None)
        studio.applied.emit(final_path)

    def _start_output(self, request, *, apply=False):
        studio = self._studio
        if not studio._parameters_ready():
            studio._toast(studio._tr("tool.preparing"))
            return
        state = studio.core.get_session(studio.session.core_id)
        if not state.success:
            studio._show_core_error(state)
            return
        studio.stop_preview()
        studio.assistant_panel.invalidate()
        self._output_generation += 1
        task_id = self._output_generation
        task = ExportTask(task_id, studio.core, studio.session.core_id, state.data.state_version,
                          request, apply=apply)
        self._output_tasks[task_id] = task
        self._output_context = (studio.session.core_id, studio._current_path, state.data.state_version, apply)
        task.signals.finished.connect(self._on_output_finished)
        progress = ProgressDialog(studio, title=studio._tr("studio.project_export", "Export Image"),
                                  text=studio._tr("studio.output_running", "Saving image…"), modal=False)
        progress.cancelled.connect(self.cancel_output)
        self._output_progress = progress
        studio._set_commit_busy(True)
        progress.show()
        self._output_pool.start(task)

    def cancel_output(self):
        task = self._output_tasks.get(self._output_generation)
        if task is not None:
            if not task.cancellation.cancel():
                return
        self._output_generation += 1
        self._output_context = None
        self._close_output_progress()
        self._studio._set_commit_busy(False)
        self._studio._schedule_pipeline_render()

    def _close_output_progress(self):
        if self._output_progress is not None:
            self._output_progress.cancelled.disconnect(self.cancel_output)
            self._output_progress.finish()
            self._output_progress.deleteLater()
            self._output_progress = None

    @Slot(int, object)
    def _on_output_finished(self, task_id, result):
        studio = self._studio
        self._output_tasks.pop(task_id, None)
        if task_id != self._output_generation:
            return
        context = self._output_context
        self._output_context = None
        self._close_output_progress()
        studio._set_commit_busy(False)
        if context is None or studio.session is None:
            return
        sid, old_path, version, apply = context
        state = studio.core.get_session(sid)
        if (studio.session.core_id != sid or studio._current_path != old_path
                or not state.success or state.data.state_version != version):
            return
        if not result.success:
            if (apply and result.error.code == "UNSUPPORTED_FORMAT"
                    and result.error.message_key == "error.export.alpha_format"):
                path = studio._apply_service.resolve_target(
                    ApplyTarget.SAVE_AS, old_path, default_ext=".png")
                state = studio.core.get_session(sid)
                if (task_id != self._output_generation or studio.session is None
                        or studio.session.core_id != sid or studio._current_path != old_path
                        or not state.success or state.data.state_version != version):
                    return
                if path:
                    self._start_output(ExportRequest(path, overwrite=True), apply=True)
                    return
            elif result.error.code != "CANCELLED":
                studio._show_core_error(result)
            studio._schedule_pipeline_render()
            return
        if apply:
            self._complete_apply(old_path, result.data.path)
        else:
            studio._toast(studio._tr("studio.exported", "Image exported"))
            studio._schedule_pipeline_render()
