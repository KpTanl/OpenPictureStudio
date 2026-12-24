"""Shape crop overlay for interactive geometric shape cropping on ImageViewer."""

from PySide6.QtCore import QRect
from PySide6.QtGui import QPainter, QPen, QPainterPath
from resources.styles.semantic_colors import OVERLAY_COLORS
from ..theme import to_qcolor
from .base_overlay import RectSelectionOverlay


class ShapeCropOverlay(RectSelectionOverlay):
    """画在 ImageViewer 上的几何形状遮罩裁剪覆盖层。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        # [x, y, w, h] in 0.0~1.0 normalized image coordinates
        self.norm_rect = [0.15, 0.15, 0.7, 0.7]
        self.shape_type = "circle"  # "circle", "ellipse", "round_rect", "rect"
        self.corner_radius = 20.0

    def set_shape_type(self, stype: str) -> None:
        self.shape_type = stype
        self.geometry_changed.emit()

    def set_corner_radius(self, r: float) -> None:
        self.corner_radius = r
        self.geometry_changed.emit()

    def get_selection_rect(self, image_rect: QRect) -> QRect:
        x, y, w, h = self.norm_rect
        px = image_rect.left() + int(x * image_rect.width())
        py = image_rect.top() + int(y * image_rect.height())
        pw = int(w * image_rect.width())
        ph = int(h * image_rect.height())
        return QRect(px, py, max(10, pw), max(10, ph))

    def paint(self, painter: QPainter, image_rect: QRect) -> None:
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return

        sel = self.get_selection_rect(image_rect)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. 构建形状路径
        shape_path = QPainterPath()
        if self.shape_type == "circle":
            side = min(sel.width(), sel.height())
            cx = sel.left() + sel.width() / 2.0
            cy = sel.top() + sel.height() / 2.0
            shape_path.addEllipse(cx - side / 2.0, cy - side / 2.0, side, side)
        elif self.shape_type == "ellipse":
            shape_path.addEllipse(sel.left(), sel.top(), sel.width(), sel.height())
        elif self.shape_type == "round_rect":
            r = min(self.corner_radius, sel.width() / 2.0, sel.height() / 2.0)
            shape_path.addRoundedRect(sel.left(), sel.top(), sel.width(), sel.height(), r, r)
        else:
            shape_path.addRect(sel.left(), sel.top(), sel.width(), sel.height())

        # 2. 全图暗色遮罩扣去形状区域
        full_path = QPainterPath()
        full_path.addRect(image_rect.left(), image_rect.top(), image_rect.width(), image_rect.height())
        mask_path = full_path.subtracted(shape_path)

        painter.fillPath(mask_path, to_qcolor(OVERLAY_COLORS["scrim"]))

        # 3. 形状高亮边框
        pen = QPen(to_qcolor(OVERLAY_COLORS["frame"]), 2)
        painter.setPen(pen)
        painter.drawPath(shape_path)

        # 4. 8 个外框调整手柄
        self._paint_handles(painter, sel)

        painter.restore()

    def _drag_to(self, dx: float, dy: float, image_rect: QRect) -> None:
        x, y, w, h = self._drag_start_rect
        left, top, right, bottom = self._dragged_edges((x, y, x + w, y + h), dx, dy)
        # 没拖到的方向沿用原来的宽高，不让加减的舍入改掉它
        corner = len(self._drag_mode) == 2
        self.norm_rect = [left, top, right - left if corner or self._drag_mode in ("e", "w") else w,
                          bottom - top if corner or self._drag_mode in ("n", "s") else h]
