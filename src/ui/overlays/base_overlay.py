"""Base overlay interface for spatial interactive tools."""

from typing import Dict, Optional

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QPainter, QMouseEvent


class ViewerOverlay(QObject):
    """画在 ImageViewer 上的空间交互覆盖层基类。

    为裁剪（Crop）、九宫格（GridCrop）、遮罩（ShapeCrop）、套索（Lasso）提供：
      - paint(painter, image_rect)
      - handle_mouse_press(event, image_rect) -> bool (True 表示拦截消费)
      - handle_mouse_move(event, image_rect) -> bool
      - handle_mouse_release(event, image_rect) -> bool
      - handle_key_press(key) -> bool
      - geometry_changed 信号
      - drag_started、drag_finished 信号：一次拖动的首尾，使用方据此把途中的多次变化记成一步
    """

    geometry_changed = Signal()
    drag_started = Signal()
    drag_finished = Signal()

    # 没按键时的鼠标移动也交给覆盖层：悬停换光标、套索的预览线都靠它。自己管追踪开关的覆盖层设为 False
    HOVER_TRACKING = True

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._viewer = None

    def set_viewer(self, viewer) -> None:
        if viewer is None:
            self.cancel_interaction()
        self._viewer = viewer

    def is_dragging(self) -> bool:
        """是否正在拖动（按下之后、松开之前）。"""
        return False

    def cancel_interaction(self) -> None:
        """从画布上取下时调用：进行到一半的拖动到此为止。"""

    def update_view(self) -> None:
        if self._viewer is not None and hasattr(self._viewer, "update"):
            self._viewer.update()

    def set_cursor(self, cursor: Qt.CursorShape) -> None:
        if self._viewer is not None and hasattr(self._viewer, "setCursor"):
            self._viewer.setCursor(cursor)

    def paint(self, painter: QPainter, image_rect: QRect) -> None:
        """在绘制完图片后调用，绘制选框、辅助线或蒙版路径。"""
        pass

    def handle_mouse_press(self, event: QMouseEvent, image_rect: QRect) -> bool:
        """鼠标按下事件。返回 True 拦截默认拖拽平移。"""
        return False

    def handle_mouse_move(self, event: QMouseEvent, image_rect: QRect) -> bool:
        """鼠标移动事件。返回 True 拦截默认拖拽平移。"""
        return False

    def handle_mouse_release(self, event: QMouseEvent, image_rect: QRect) -> bool:
        """鼠标释放事件。返回 True 拦截默认拖拽平移。"""
        return False

    def handle_key_press(self, key: int) -> bool:
        """宿主把没有别人处理的按键交给覆盖层。返回 True 表示已处理。"""
        return False


class RectSelectionOverlay(ViewerOverlay):
    """带八个手柄的矩形选框：手柄位置、命中判断，以及一次拖动的取消与结束。

    子类按下时用 _hit_test 定下 _drag_mode 并记下起点，移动时按 _drag_mode 改选区。
    """

    HANDLE_SIZE = 8

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._drag_mode: Optional[str] = None
        self._drag_start_pos = QPoint()

    def is_dragging(self) -> bool:
        return self._drag_mode is not None

    def cancel_interaction(self) -> None:
        if self._drag_mode is not None:
            self._drag_mode = None
            self.drag_finished.emit()

    def _get_handles(self, sel: QRect) -> Dict[str, QPoint]:
        cx = sel.left() + sel.width() // 2
        cy = sel.top() + sel.height() // 2
        return {
            "nw": QPoint(sel.left(), sel.top()),
            "n": QPoint(cx, sel.top()),
            "ne": QPoint(sel.right(), sel.top()),
            "e": QPoint(sel.right(), cy),
            "se": QPoint(sel.right(), sel.bottom()),
            "s": QPoint(cx, sel.bottom()),
            "sw": QPoint(sel.left(), sel.bottom()),
            "w": QPoint(sel.left(), cy),
        }

    def _hit_test(self, pos: QPoint, sel: QRect) -> Optional[str]:
        hs = self.HANDLE_SIZE + 4
        for name, pt in self._get_handles(sel).items():
            if QRect(pt.x() - hs // 2, pt.y() - hs // 2, hs, hs).contains(pos):
                return name
        if sel.contains(pos):
            return "move"
        return None

    def handle_mouse_release(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if self._drag_mode is not None:
            self._drag_mode = None
            self.set_cursor(Qt.CursorShape.ArrowCursor)
            self.drag_finished.emit()
            return True
        return False
