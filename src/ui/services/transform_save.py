from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ...application.storage_workspaces import ManagedWorkspace
from ...core.raw_loader import load_image

logger = logging.getLogger(__name__)


class PendingImage:
    """看图模式里一次旋转或翻转的结果。

    原图的解码与变换都慢，界面线程只登记、不取用；第一个调用 result 的后台线程算一次，
    之后都拿同一份。连续变换时 source 是上一次的 PendingImage，否则是原图路径。
    """

    def __init__(self, source, transform):
        self._source, self._transform = source, transform
        self._lock = Lock()
        self._image = None

    @property
    def ready(self) -> bool:
        return self._image is not None

    def result(self) -> Image.Image:
        with self._lock:
            if self._image is None:
                source = self._source
                image = source.result() if isinstance(source, PendingImage) else load_image(source)
                self._image = self._transform(image)
                self._source = None
            return self._image


@dataclass(frozen=True)
class TransformSaveRequest:
    source_path: str
    source_revision: int
    generation: int
    target_path: Path


class _TransformSaveSignals(QObject):
    finished = Signal(object, str)


class TransformSaveWorker(QRunnable):
    def __init__(self, image: PendingImage, request: TransformSaveRequest, output_service, *, workspace=None):
        super().__init__()
        self._output_service = output_service
        self._image = image
        self._request = request
        self.signals = _TransformSaveSignals()
        self._workspace = workspace

    def run(self) -> None:
        error = ""
        try:
            from contextlib import nullcontext
            image = self._image.result()
            budget = self._workspace.reserve(image.width * image.height * 8 + 1024 ** 2) if self._workspace else nullcontext()
            with budget:
                self._output_service.save(image, self._request.target_path)
        except Exception as exc:
            logger.exception(
                "Failed to save transformed image to %s", self._request.target_path
            )
            error = str(exc)
        self.signals.finished.emit(self._request, error)


class TransformSaveController(QObject):
    """看图模式的旋转与翻转。

    画面先即时转动；原图的解码、变换与写入在后台进行，写到临时目录后替换当前照片。
    连续变换接在上一次结果后面。切图、进入编辑或关闭时作废，过期的保存结果只回收临时目录。
    """

    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._image: PendingImage | None = None
        self._revision: int | None = None
        self._generation = 0
        self._workspaces: dict[str, ManagedWorkspace] = {}

    def pending_image(self, revision: int) -> PendingImage | None:
        """照片版本 revision 上最近一次变换的结果；没有变换或照片已换时为 None。"""
        return self._image if self._revision == revision else None

    def apply(self, transform, label: str, display) -> None:
        """登记一次变换：display(viewer) 即时转动画面，原图在后台变换并保存。"""
        host = self._host
        source_path, source_revision = host.manager.current_path, host.manager.current_revision
        if not source_path or host.viewer.is_loading or not host.viewer.has_image:
            return
        result = PendingImage(self.pending_image(source_revision) or source_path, transform)
        self._image, self._revision = result, source_revision
        self._generation += 1
        display(host.viewer)
        width, height = host.viewer.image_size
        host.show_toast(host._tr("status.transform.result", "{label}: {width} × {height} px",
                                 label=label, width=width, height=height))
        try:
            self._start_save(result, source_path, source_revision)
        except OSError as exc:
            logger.exception("Failed to start transform save for %s", source_path)
            host.show_toast(host._tr("status.save_failed", "Save failed: {error}", error=str(exc)), 5000)

    def invalidate(self) -> None:
        """作废当前的变换结果；还在后台的保存完成后只回收临时目录。"""
        self._generation += 1
        self._image = self._revision = None

    def close(self) -> None:
        """关闭窗口：作废变换并回收全部临时目录。"""
        self.invalidate()
        for directory in list(self._workspaces):
            self._discard(directory)

    def _start_save(self, image: PendingImage, source_path: str, source_revision: int) -> None:
        workspace = ManagedWorkspace("transforms")
        self._workspaces[workspace.name] = workspace
        ext = Path(source_path).suffix.lower()
        if ext not in (".png", ".webp", ".bmp", ".tiff", ".tif"):
            ext = ".png"
        request = TransformSaveRequest(source_path=source_path, source_revision=source_revision,
                                       generation=self._generation,
                                       target_path=Path(workspace.name) / f"transformed{ext}")
        worker = TransformSaveWorker(image, request, self._host._output_service, workspace=workspace)
        worker.signals.finished.connect(self._on_saved)
        QThreadPool.globalInstance().start(worker)

    @Slot(object, str)
    def _on_saved(self, request: TransformSaveRequest, error: str) -> None:
        host, manager = self._host, self._host.manager
        directory = str(request.target_path.parent)
        if (request.generation != self._generation or request.source_revision != manager.current_revision
                or request.source_path != manager.current_path):
            self._discard(directory)
            return
        if error:
            self._discard(directory)
            if self._image is not None and not self._image.ready:
                # 原图没读出来，变换没有结果：撤回已经显示的旋转 / 翻转
                self.invalidate()
                host.viewer.set_image(request.source_path)
            if error.startswith("storage."):
                error = host._tr(error)
            host.show_toast(host._tr("status.save_failed", "Save failed: {error}", error=error), 5000)
            return
        target = str(request.target_path)
        if not manager.replace_current_image(target):
            self._discard(directory)
            return
        host._update_image_path_in_panels(request.source_path, target)
        host._load_current()
        if request.source_path not in manager.image_list:
            # 被替换下来的上一张：是上一次变换的结果就回收它的临时目录，并清掉它的编辑记录
            self._discard(os.path.dirname(request.source_path))
            host._edit_state_store.clear_path(request.source_path)

    def _discard(self, directory: str) -> None:
        workspace = self._workspaces.pop(directory, None)
        if workspace is not None:
            workspace.cleanup()
