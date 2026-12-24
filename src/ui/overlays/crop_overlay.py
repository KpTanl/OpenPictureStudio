"""Crop overlay for interactive rectangular cropping on ImageViewer."""

from typing import Optional, Tuple
from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QPainter, QPen
from resources.styles.semantic_colors import OVERLAY_COLORS
from ..theme import to_qcolor
from .base_overlay import RectSelectionOverlay


class CropOverlay(RectSelectionOverlay):
    """画在 ImageViewer 上的矩形裁剪选区覆盖层。

    采用归一化相对坐标系 (0.0 ~ 1.0)，在窗口缩放、自适应变换和高 DPI 缩放时
    永远与底层图像像素完全贴合，毫无错位。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # [l, t, r, b] 归一化选区
        self._norm = [0.1, 0.1, 0.9, 0.9]
        self._aspect_ratio: Optional[float] = None
        # 画面的像素宽高：固定比例按像素算，归一化坐标要靠它换算；不知道时用画布上的显示尺寸
        self._image_size: Optional[Tuple[int, int]] = None

    @property
    def norm_rect(self) -> list[float]:
        return list(self._norm)

    @property
    def aspect_ratio(self) -> Optional[float]:
        return self._aspect_ratio

    def restore_geometry(self, rect=None, aspect_ratio=None, image_size=None):
        self._norm = list(rect or (0, 0, 1, 1))
        self._aspect_ratio = aspect_ratio
        if image_size is not None:
            self._image_size = tuple(image_size)
        self.update_view()

    def set_aspect_ratio(self, ratio: Optional[float | str], image_width: int = 1, image_height: int = 1) -> None:
        """设置宽高比约束（如 1.0, '1:1', 16/9 等，None 为自由裁切）。"""
        if isinstance(ratio, str):
            if ":" in ratio:
                parts = ratio.split(":")
                try:
                    ratio = float(parts[0]) / float(parts[1])
                except (ValueError, ZeroDivisionError):
                    ratio = None
            else:
                try:
                    ratio = float(ratio)
                except ValueError:
                    ratio = None
        self._aspect_ratio = ratio
        if image_width > 1 and image_height > 1:
            self._image_size = (image_width, image_height)
        if ratio and ratio > 0 and image_width > 0 and image_height > 0:
            # 调整归一化选区以满足宽高比
            l, t, r, b = self._norm
            cur_w = (r - l) * image_width
            cur_h = (b - t) * image_height

            target_w = cur_h * ratio
            if target_w <= (r - l) * image_width:
                cx = (l + r) / 2.0
                norm_half_w = (target_w / image_width) / 2.0
                self._norm[0] = max(0.0, cx - norm_half_w)
                self._norm[2] = min(1.0, cx + norm_half_w)
            else:
                target_h = cur_w / ratio
                cy = (t + b) / 2.0
                norm_half_h = (target_h / image_height) / 2.0
                self._norm[1] = max(0.0, cy - norm_half_h)
                self._norm[3] = min(1.0, cy + norm_half_h)

        self.geometry_changed.emit()

    def get_selection_rect(self, image_rect: QRect) -> QRect:
        """根据当前归一化选区与图像绘制区域计算视口像素矩形。"""
        l, t, r, b = self._norm
        x = image_rect.left() + int(l * image_rect.width())
        y = image_rect.top() + int(t * image_rect.height())
        w = int((r - l) * image_rect.width())
        h = int((b - t) * image_rect.height())
        return QRect(x, y, max(1, w), max(1, h))

    get_pixel_rect = get_selection_rect

    def get_crop_box(self, orig_w: int, orig_h: int) -> Tuple[int, int, int, int]:
        """获取在原图物理坐标系中的 (left, top, right, bottom)。"""
        l, t, r, b = self._norm
        x1 = max(0, min(orig_w - 1, int(round(l * orig_w))))
        y1 = max(0, min(orig_h - 1, int(round(t * orig_h))))
        x2 = max(x1 + 1, min(orig_w, int(round(r * orig_w))))
        y2 = max(y1 + 1, min(orig_h, int(round(b * orig_h))))
        return (x1, y1, x2, y2)

    def paint(self, painter: QPainter, image_rect: QRect) -> None:
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return

        sel = self.get_selection_rect(image_rect)

        painter.save()
        # 1. 绘制暗色半透明遮罩
        mask_color = to_qcolor(OVERLAY_COLORS["scrim"])
        painter.fillRect(image_rect.left(), image_rect.top(), image_rect.width(), sel.top() - image_rect.top(), mask_color)
        painter.fillRect(image_rect.left(), sel.bottom() + 1, image_rect.width(), image_rect.bottom() - sel.bottom(), mask_color)
        painter.fillRect(image_rect.left(), sel.top(), sel.left() - image_rect.left(), sel.height(), mask_color)
        painter.fillRect(sel.right() + 1, sel.top(), image_rect.right() - sel.right(), sel.height(), mask_color)

        # 2. 九宫格构图辅助线
        guide_pen = QPen(to_qcolor(OVERLAY_COLORS["guide"]), 1, Qt.PenStyle.DashLine)
        painter.setPen(guide_pen)
        x_step = sel.width() / 3.0
        y_step = sel.height() / 3.0
        painter.drawLine(int(sel.left() + x_step), sel.top(), int(sel.left() + x_step), sel.bottom())
        painter.drawLine(int(sel.left() + x_step * 2), sel.top(), int(sel.left() + x_step * 2), sel.bottom())
        painter.drawLine(sel.left(), int(sel.top() + y_step), sel.right(), int(sel.top() + y_step))
        painter.drawLine(sel.left(), int(sel.top() + y_step * 2), sel.right(), int(sel.top() + y_step * 2))

        # 3. 选框亮白边框
        border_pen = QPen(to_qcolor(OVERLAY_COLORS["frame"]), 2)
        painter.setPen(border_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(sel)

        # 4. 8 个调节手柄
        self._paint_handles(painter, sel)

        painter.restore()

    def _drag_to(self, dx: float, dy: float, image_rect: QRect) -> None:
        shape = self._view_ratio(image_rect)
        if shape is None or self._drag_mode == "move":
            self._norm = self._dragged_edges(self._drag_start_rect, dx, dy)
        else:
            self._norm = self._resized_in_ratio(self._drag_mode, dx, dy, shape)

    def _view_ratio(self, image_rect: QRect) -> Optional[float]:
        """选了固定比例时，框在归一化坐标里的宽除以高；自由裁切时为 None。"""
        if not self._aspect_ratio or self._aspect_ratio <= 0:
            return None
        width, height = self._image_size or (image_rect.width(), image_rect.height())
        return self._aspect_ratio * height / width

    def _resized_in_ratio(self, mode: str, dx: float, dy: float, shape: float) -> list[float]:
        """按固定比例拖手柄之后的框。

        拖角时对角不动，宽高取鼠标带出的较大一边；拖边时对边不动，另一个方向以原来的中线为中心伸缩。
        框碰到画面边缘就停在能保持比例的最大尺寸。"""
        sl, st, sr, sb = self._drag_start_rect
        smallest = self.MIN_SPAN * max(1.0, shape)
        if len(mode) == 2:
            east, south = "e" in mode, "s" in mode
            anchor_x, anchor_y = (sl if east else sr), (st if south else sb)
            width = (sr + dx - anchor_x) if east else (anchor_x - sl - dx)
            height = (sb + dy - anchor_y) if south else (anchor_y - st - dy)
            limit = min(1.0 - anchor_x if east else anchor_x, shape * (1.0 - anchor_y if south else anchor_y))
            width = min(limit, max(width, shape * height, smallest))
            height = width / shape
            left, right = (anchor_x, anchor_x + width) if east else (anchor_x - width, anchor_x)
            top, bottom = (anchor_y, anchor_y + height) if south else (anchor_y - height, anchor_y)
        elif mode in ("e", "w"):
            middle = (st + sb) / 2.0
            width = (sr + dx - sl) if mode == "e" else (sr - sl - dx)
            limit = min(1.0 - sl if mode == "e" else sr, shape * 2.0 * min(middle, 1.0 - middle))
            width = min(limit, max(width, smallest))
            height = width / shape
            left, right = (sl, sl + width) if mode == "e" else (sr - width, sr)
            top, bottom = middle - height / 2.0, middle + height / 2.0
        else:
            middle = (sl + sr) / 2.0
            height = (sb + dy - st) if mode == "s" else (sb - st - dy)
            limit = min(shape * (1.0 - st if mode == "s" else sb), 2.0 * min(middle, 1.0 - middle))
            width = min(limit, max(shape * height, smallest))
            height = width / shape
            top, bottom = (st, st + height) if mode == "s" else (sb - height, sb)
            left, right = middle - width / 2.0, middle + width / 2.0
        return [min(1.0, max(0.0, value)) for value in (left, top, right, bottom)]
