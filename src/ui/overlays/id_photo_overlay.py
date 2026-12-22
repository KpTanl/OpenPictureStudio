"""证件照的裁切框：锁在规格的宽高比上，带头顶与下巴的指引；没有找到人脸时先不画指引。

平时只在头顶与下巴的位置各画一道短弧，名字标在框外，不挡住脸；拖动时再画出头和肩的轮廓，说明人该放在哪里。

坐标是相对画布上那幅画面（这一步的输入）的比例 [左, 上, 右, 下]。比例按画面的像素计算，拖动时由画面在画布上
的宽高换算，所以框在任何缩放下都保持规格的形状。框的位置只由面板经 ``set_frame()`` 回填；用户拖动时发出
``geometry_changed``，一次拖动的首尾由 ``drag_started``、``drag_finished`` 标出。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QMouseEvent, QPainter, QPainterPath, QPen

from resources.styles.semantic_colors import OVERLAY_COLORS
from ...core.tools.id_photo import PORTRAIT_GUIDE
from ..theme import to_qcolor
from .base_overlay import ViewerOverlay

# 框的高度至少是画面高度的这么多
_MIN_HEIGHT = 0.08
# 头部轮廓的右半边：头顶到太阳穴、太阳穴到下巴两段曲线，横向以头宽、纵向以头长为单位；左半边是它的镜像
_HEAD_TOP_CURVE = ((0.0, 0.0), (0.32, 0.0), (0.5, 0.17), (0.5, 0.42))
_HEAD_CHIN_CURVE = ((0.0, 1.0), (0.28, 1.0), (0.5, 0.72), (0.5, 0.42))
# 头顶与下巴的短弧各取所在那段曲线的这么多；标签离框沿的距离
_ARC_PART = 0.3
_TAG_GAP = 8


def _curve_start(points, part: float):
    """一段三次曲线从起点起的前 part 部分，仍是三次曲线。"""
    def between(a, b):
        return a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part

    a, b, c = (between(points[index], points[index + 1]) for index in range(3))
    d, e = between(a, b), between(b, c)
    return points[0], a, d, between(d, e)


def _head_path(center_x: float, top: float, height: float, part: float = 1.0) -> QPainterPath:
    """头部轮廓；part 小于 1 时只画头顶与下巴正中向两侧的这一部分。"""
    width = height * PORTRAIT_GUIDE["head_aspect"]
    path = QPainterPath()
    for curve in (_HEAD_TOP_CURVE, _HEAD_CHIN_CURVE):
        right = [QPointF(center_x + x * width, top + y * height) for x, y in _curve_start(curve, part)]
        left = [QPointF(2 * center_x - point.x(), point.y()) for point in right]
        path.moveTo(left[3])
        path.cubicTo(left[2], left[1], left[0])
        path.cubicTo(right[1], right[2], right[3])
    return path


def _shoulder_lines(selection: QRectF, top: float, height: float) -> QPainterPath:
    """从下颌两侧到框沿的脖子与肩线。"""
    center_x, half = selection.center().x(), selection.width() / 2
    neck = height * PORTRAIT_GUIDE["head_aspect"] * 0.34
    path = QPainterPath()
    for side in (-1, 1):
        def at(x, y):
            return QPointF(center_x + side * x, top + y * height)

        path.moveTo(at(neck, 0.88))
        path.cubicTo(at(neck, 1.02), at(neck * 0.96, 1.10), at(neck * 1.3, 1.145))
        path.cubicTo(at(neck + (half - neck) * 0.45, 1.20), at(neck + (half - neck) * 0.85, 1.19), at(half, 1.30))
    return path


def _stroke(painter: QPainter, path: QPainterPath, width: float) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for color, extra in (("portrait_edge", 2.0), ("portrait_guide", 0.0)):
        painter.setPen(QPen(to_qcolor(OVERLAY_COLORS[color]), width + extra, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)


class IDPhotoOverlay(ViewerOverlay):
    HANDLE_SIZE = 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self._norm = [0.0, 0.0, 1.0, 1.0]
        self._ratio = 1.0
        self._head_label = ""
        self._chin_label = ""
        self._guides = False
        self._drag_mode: Optional[str] = None
        self._drag_start = QPoint()
        self._drag_norm = list(self._norm)

    @property
    def norm_rect(self) -> list[float]:
        return list(self._norm)

    def set_frame(self, rect, ratio: float) -> None:
        """程序回填框的位置与规格的宽高比，不发出信号。"""
        self._norm = [float(value) for value in rect]
        self._ratio = float(ratio)
        self.update_view()

    def set_labels(self, head: str, chin: str) -> None:
        self._head_label, self._chin_label = head, chin
        self.update_view()

    def set_guides_visible(self, visible: bool) -> None:
        if self._guides != visible:
            self._guides = visible
            self.update_view()

    def is_dragging(self) -> bool:
        return self._drag_mode is not None

    def cancel_interaction(self) -> None:
        if self._drag_mode is not None:
            self._drag_mode = None
            self.drag_finished.emit()

    def _selection(self, image_rect: QRect) -> QRectF:
        left, top, right, bottom = self._norm
        return QRectF(image_rect.left() + left * image_rect.width(), image_rect.top() + top * image_rect.height(),
                      (right - left) * image_rect.width(), (bottom - top) * image_rect.height())

    def _corners(self, selection: QRectF) -> dict[str, QPointF]:
        return {"nw": selection.topLeft(), "ne": selection.topRight(),
                "sw": selection.bottomLeft(), "se": selection.bottomRight()}

    def paint(self, painter: QPainter, image_rect: QRect) -> None:
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return
        selection = self._selection(image_rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 框外压暗：一整块带洞的遮罩，分块填会在拼缝处叠出细线
        scrim = QPainterPath()
        scrim.setFillRule(Qt.FillRule.OddEvenFill)
        scrim.addRect(QRectF(image_rect))
        scrim.addRect(selection)
        painter.fillPath(scrim, to_qcolor(OVERLAY_COLORS["scrim"]))

        if self._guides:
            self._paint_guides(painter, selection)

        painter.setPen(QPen(to_qcolor(OVERLAY_COLORS["frame"]), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(selection)
        size = self.HANDLE_SIZE
        painter.setPen(QPen(to_qcolor(OVERLAY_COLORS["handle"]), 1))
        painter.setBrush(to_qcolor(OVERLAY_COLORS["handle"]))
        for point in self._corners(selection).values():
            painter.drawRect(QRectF(point.x() - size / 2, point.y() - size / 2, size, size))
        painter.restore()

    def _paint_guides(self, painter: QPainter, selection: QRectF) -> None:
        head_top = selection.top() + selection.height() * PORTRAIT_GUIDE["head_top_ratio"]
        chin = selection.top() + selection.height() * PORTRAIT_GUIDE["chin_ratio"]
        head_height = chin - head_top
        center_x = selection.center().x()
        painter.save()
        painter.setClipRect(selection)
        if self.is_dragging():
            _stroke(painter, _head_path(center_x, head_top, head_height), 1.4)
            _stroke(painter, _shoulder_lines(selection, head_top, head_height), 1.4)
        _stroke(painter, _head_path(center_x, head_top, head_height, _ARC_PART), 2.2)
        painter.restore()
        for text, y in ((self._head_label, head_top), (self._chin_label, chin)):
            self._paint_tag(painter, selection, text, y)

    def _paint_tag(self, painter: QPainter, selection: QRectF, text: str, y: float) -> None:
        """框左沿外的名字；左边放不下时翻到框内。"""
        if not text:
            return
        metrics = painter.fontMetrics()
        width, height = metrics.horizontalAdvance(text) + 12, metrics.height() + 4
        left = selection.left() - _TAG_GAP - width
        if left < 0:
            left = selection.left() + _TAG_GAP
        box = QRectF(left, y - height / 2, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(to_qcolor(OVERLAY_COLORS["portrait_tag"]))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(to_qcolor(OVERLAY_COLORS["portrait_guide"]))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _hit_test(self, position: QPoint, selection: QRectF) -> Optional[str]:
        reach = self.HANDLE_SIZE + 4
        for name, point in self._corners(selection).items():
            if abs(position.x() - point.x()) <= reach / 2 + 1 and abs(position.y() - point.y()) <= reach / 2 + 1:
                return name
        return "move" if selection.contains(QPointF(position)) else None

    def handle_mouse_press(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or image_rect.width() <= 0 or image_rect.height() <= 0:
            return False
        mode = self._hit_test(event.pos(), self._selection(image_rect))
        if mode is None:
            return False
        self._drag_mode = mode
        self._drag_start = event.pos()
        self._drag_norm = list(self._norm)
        self.drag_started.emit()
        self.update_view()
        return True

    def handle_mouse_move(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return False
        if self._drag_mode is None:
            mode = self._hit_test(event.pos(), self._selection(image_rect))
            cursors = {"nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
                       "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
                       "move": Qt.CursorShape.SizeAllCursor}
            self.set_cursor(cursors.get(mode, Qt.CursorShape.ArrowCursor))
            return False

        dx = (event.pos().x() - self._drag_start.x()) / image_rect.width()
        dy = (event.pos().y() - self._drag_start.y()) / image_rect.height()
        left, top, right, bottom = self._drag_norm
        if self._drag_mode == "move":
            width, height = right - left, bottom - top
            left = min(max(0.0, left + dx), 1.0 - width)
            top = min(max(0.0, top + dy), 1.0 - height)
            self._norm = [left, top, left + width, top + height]
        else:
            self._norm = self._resized(self._drag_mode, dx, dy, image_rect.width() / image_rect.height())
        self.geometry_changed.emit()
        self.update_view()
        return True

    def _resized(self, corner: str, dx: float, dy: float, image_aspect: float) -> list[float]:
        """拖一个角：对角不动，按规格的宽高比收放，收在画面以内，不小于最小高度。"""
        left, top, right, bottom = self._drag_norm
        # 框在比例坐标里的宽高比：像素宽高比除以画面的宽高比
        span = self._ratio / image_aspect
        anchor_x = right if corner in ("nw", "sw") else left
        anchor_y = bottom if corner in ("nw", "ne") else top
        width = (right - left) + (-dx if corner in ("nw", "sw") else dx)
        height = (bottom - top) + (-dy if corner in ("nw", "ne") else dy)
        height = max(height, width / span)
        room_x = anchor_x if corner in ("nw", "sw") else 1.0 - anchor_x
        room_y = anchor_y if corner in ("nw", "ne") else 1.0 - anchor_y
        height = max(_MIN_HEIGHT, min(height, room_y, room_x / span))
        width = height * span
        new_left = anchor_x - width if corner in ("nw", "sw") else anchor_x
        new_top = anchor_y - height if corner in ("nw", "ne") else anchor_y
        return [new_left, new_top, new_left + width, new_top + height]

    def handle_mouse_release(self, event: QMouseEvent, image_rect: QRect) -> bool:
        if self._drag_mode is None:
            return False
        self._drag_mode = None
        self.set_cursor(Qt.CursorShape.ArrowCursor)
        self.drag_finished.emit()
        self.update_view()
        return True
