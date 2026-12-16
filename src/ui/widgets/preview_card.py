from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPen, QTransform
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout

from resources.styles.theme_variables import (FONT_SIZE_BODY, FONT_SIZE_CAPTION, PREVIEW_CARD_HEIGHT,
                                              RADIUS_CONTROL, SPACING_MD, SPACING_SM, SPACING_XS, px)
from ..icons import themed_icon
from ..theme import get_theme_tokens, to_qcolor
from .apple_button import AppleIconButton

PREVIEW_RING = 4
_NAME_HEIGHT = 20
_PAD = px(SPACING_MD)
_PICTURE = PREVIEW_CARD_HEIGHT - 2 * _PAD
_CHEVRON = 16
_CLEAR = AppleIconButton.SMALL


def _draw_picture(painter, rect, image):
    """把缩略图铺满 rect，多出来的裁掉：左右居中；上下偏上，竖幅人像能露出脸。还没算好时画底色。"""
    painter.setPen(Qt.PenStyle.NoPen)
    if image is None:
        painter.setBrush(to_qcolor(get_theme_tokens()["control"]))
    else:
        scale = max(rect.width() / image.width(), rect.height() / image.height())
        brush = QBrush(image)
        brush.setTransform(QTransform(scale, 0, 0, scale, rect.left() + (rect.width() - image.width() * scale) / 2,
                                      rect.top() + (rect.height() - image.height() * scale) * .25))
        painter.setBrush(brush)
    painter.drawRoundedRect(rect, px(RADIUS_CONTROL), px(RADIUS_CONTROL))


def _font(base, size, weight=QFont.Weight.Normal):
    font = QFont(base)
    font.setPixelSize(px(size))
    font.setWeight(weight)
    return font


def _draw_text(painter, rect, text, alignment=Qt.AlignmentFlag.AlignLeft):
    """放不下时在末尾省略；返回实际占的宽度。"""
    text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
    painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | alignment, text)
    return painter.fontMetrics().horizontalAdvance(text)


class PreviewTileDelegate(QStyledItemDelegate):
    """预览网格：方形缩略图，下面一行名字。横图竖图都裁成同样大小，名字的位置不随照片变。"""

    def __init__(self, parent, thumbnail):
        super().__init__(parent)
        self._thumbnail = thumbnail

    @staticmethod
    def tile_size(width) -> QSize:
        return QSize(width, width + _NAME_HEIGHT + px(SPACING_SM))

    def sizeHint(self, option, index) -> QSize:
        return self.parent().gridSize()

    def paint(self, painter, option, index) -> None:
        tokens = get_theme_tokens()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        frame = QRectF(option.rect).adjusted(0, 0, 0, -_NAME_HEIGHT - px(SPACING_SM))
        picture = frame.adjusted(PREVIEW_RING, PREVIEW_RING, -PREVIEW_RING, -PREVIEW_RING)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        _draw_picture(painter, picture, self._thumbnail(index.data(Qt.ItemDataRole.UserRole)))
        if selected or hovered:
            painter.setPen(QPen(to_qcolor(tokens["accent" if selected else "control_border"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(frame.adjusted(1, 1, -1, -1), px(RADIUS_CONTROL) + 3, px(RADIUS_CONTROL) + 3)
        painter.setFont(_font(option.font, FONT_SIZE_CAPTION, QFont.Weight.DemiBold if selected else QFont.Weight.Normal))
        painter.setPen(to_qcolor(tokens["accent" if selected else "text_primary" if hovered else "text_secondary"]))
        _draw_text(painter, QRectF(frame.left(), frame.bottom() - 1, frame.width(), _NAME_HEIGHT), index.data(),
                   Qt.AlignmentFlag.AlignHCenter)
        painter.restore()


class PreviewCard(QPushButton):
    """可展开的预览卡，带缩略图、标题、详情、行内控件和清除按钮。"""

    cleared = Signal()

    def __init__(self, control, parent=None):
        super().__init__(parent)
        self.setObjectName("previewCard")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(PREVIEW_CARD_HEIGHT)
        self._image, self._name, self._detail = None, "", ""
        # 上一行是名字，右边是去掉按钮和箭头；下一行是行内控件。文字和箭头自己画，点在上面就是点卡片
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_PAD + _PICTURE + _PAD, _PAD, _PAD, _PAD)
        layout.setSpacing(0)
        top = QHBoxLayout()
        top.addStretch()
        self.clear_button = AppleIconButton("x", _CLEAR, self)
        self.clear_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clear_button.clicked.connect(self.cleared)
        top.addWidget(self.clear_button)
        top.addSpacing(px(SPACING_XS) + _CHEVRON)
        layout.addLayout(top, 1)
        self._control = control
        control.setParent(self)
        control.setCursor(Qt.CursorShape.ArrowCursor)
        layout.addWidget(control, 1)

    def set_image(self, image):
        self._image = image
        self.update()

    def set_content(self, image, name, detail, active):
        self._image, self._name, self._detail = image, name, detail
        self._control.setVisible(active)
        self.clear_button.setVisible(active)
        self.setAccessibleName(name)
        self.setAccessibleDescription(detail)
        self.update()

    def hitButton(self, pos) -> bool:
        return not (self._control.isVisible() and self._control.geometry().contains(pos)) and super().hitButton(pos)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        tokens = get_theme_tokens()
        painter = QPainter(self)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        _draw_picture(painter, QRectF(_PAD, _PAD, _PICTURE, _PICTURE), self._image)
        row = _PICTURE // 2
        empty = self._control.isHidden()
        right = self.width() - _PAD - _CHEVRON
        chevron_top = (self.height() if empty else 2 * _PAD + row) - _CHEVRON
        themed_icon("chevron-up" if self.isChecked() else "chevron-down").paint(
            painter, QRect(right, chevron_top // 2, _CHEVRON, _CHEVRON))
        left = _PAD + _PICTURE + _PAD
        name = QRectF(left, _PAD, right - left - px(SPACING_SM) - (0 if empty else _CLEAR), row)
        name_font = _font(self.font(), FONT_SIZE_BODY, QFont.Weight.DemiBold)
        detail_font = _font(self.font(), FONT_SIZE_CAPTION)
        gap = px(SPACING_SM)
        if empty:
            name_room = name.width()
        else:
            painter.setFont(detail_font)
            detail_need = painter.fontMetrics().horizontalAdvance(self._detail) + gap if self._detail else 0
            painter.setFont(name_font)
            name_need = painter.fontMetrics().horizontalAdvance(self._name)
            name_room = max(min(name_need, name.width() * .6), name.width() - detail_need)
        painter.setFont(name_font)
        painter.setPen(to_qcolor(tokens["text_primary"]))
        used = _draw_text(painter, QRectF(name.left(), name.top(), max(0.0, name_room), name.height()), self._name)
        painter.setFont(detail_font)
        painter.setPen(to_qcolor(tokens["text_secondary"]))
        detail_rect = name.translated(0, row) if empty else name.adjusted(used + gap if used else 0, 1, 0, 1)
        if detail_rect.width() > 0:
            _draw_text(painter, detail_rect, self._detail)
