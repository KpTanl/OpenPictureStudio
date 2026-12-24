"""Base overlay interface for spatial interactive tools."""

from typing import Dict, Optional

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPen

from resources.styles.semantic_colors import OVERLAY_COLORS
from ..theme import to_qcolor

_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
    "w": Qt.CursorShape.SizeHorCursor, "e": Qt.CursorShape.SizeHorCursor,
    "move": Qt.CursorShape.SizeAllCursor,
}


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
    """带八个手柄的矩形选框：手柄的位置与绘制、命中判断、悬停光标，以及一次拖动的开始、取消与结束。

    子类给出选区 norm_rect 与它在视口里的矩形 get_selection_rect，并在 _drag_to 里按拖动量改选区；
    拖动开始时的选区记在 _drag_start_rect。
    """

    HANDLE_SIZE = 8
    # 选框最小的边长，占画面的比例
    MIN_SPAN = 0.05

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._drag_mode: Optional[str] = None
        self._drag_start_pos = QPoint()
        self._drag_start_rect: list[float] = []

    def get_selection_rect(self, image_rect: QRect) -> QRect:
        raise NotImplementedError

    def _drag_to(self, dx: float, dy: float, image_rect: QRect) -> None:
        """按相对画面宽高的拖动量改选区；拖的是哪里见 _drag_mode。"""
        raise NotImplementedError

    def _dragged_edges(self, edges, dx: float, dy: float) -> list[float]:
        """自由拖动之后的左、上、右、下：整体移动不出画面，拖手柄时框不小于 MIN_SPAN。"""
        left, top, right, bottom = edges
        if self._drag_mode == "move":
            width, height = right - left, bottom - top
            left = max(0.0, min(1.0 - width, left + dx))
            top = max(0.0, min(1.0 - height, top + dy))
            return [left, top, left + width, top + height]
        moved = list(edges)
        if "w" in self._drag_mode:
            moved[0] = min(right - self.MIN_SPAN, max(0.0, left + dx))
        if "n" in self._drag_mode:
            moved[1] = min(bottom - self.MIN_SPAN, max(0.0, top + dy))
        if "e" in self._drag_mode:
            moved[2] = max(left + self.MIN_SPAN, min(1.0, right + dx))
        if "s" in self._drag_mode:
            moved[3] = max(top + self.MIN_SPAN, min(1.0, bottom + dy))
        return moved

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

    def _paint_handles(self, painter: QPainter, sel: QRect) -> None:
        hs = self.HANDLE_SIZE
        painter.setPen(QPen(to_qcolor(OVERLAY_COLORS["handle"]), 1))
        painter.setBrush(to_qcolor(OVERLAY_COLORS["handle"]))
        for pt in self._get_handles(sel).values():
            painter.drawRect(pt.x() - hs // 2, pt.y() - hs // 2, hs, hs)

    def handle_mouse_press(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or image_rect.width() <= 0:
            return False
        mode = self._hit_test(event.pos(), self.get_selection_rect(image_rect))
        if mode is None:
            return False
        self._drag_mode = mode
        self._drag_start_pos = event.pos()
        self._drag_start_rect = list(self.norm_rect)
        self.drag_started.emit()
        return True

    def handle_mouse_move(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return False
        if self._drag_mode is None:
            mode = self._hit_test(event.pos(), self.get_selection_rect(image_rect))
            self.set_cursor(_CURSORS.get(mode, Qt.CursorShape.ArrowCursor))
            return False
        offset = event.pos() - self._drag_start_pos
        self._drag_to(offset.x() / image_rect.width(), offset.y() / image_rect.height(), image_rect)
        self.geometry_changed.emit()
        self.update_view()
        return True

    def handle_mouse_release(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if self._drag_mode is not None:
            self._drag_mode = None
            self.set_cursor(Qt.CursorShape.ArrowCursor)
            self.drag_finished.emit()
            return True
        return False
