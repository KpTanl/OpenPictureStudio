"""选滤镜用的两个控件：写着当前滤镜的卡片，和点开后接在它下面的下拉窗口。

都只管显示和点击：缩略图按滤镜编号向 thumbnail 取，选中哪个、展开还是收起由滤镜面板决定。
窗口从卡片的位置铺起，卡片叠在它上面，展开时两者看起来是一整块。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPen, QTransform
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QScrollBar, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from resources.styles.theme_variables import (CONTROL_HEIGHT_COMPACT, FILTER_CARD_HEIGHT, FONT_SIZE_BODY, FONT_SIZE_CAPTION,
                                              RADIUS_CONTROL, RADIUS_PANEL, SPACING_MD, SPACING_SM, SPACING_XS, px)
from ..icons import themed_icon
from ..theme import get_theme_tokens, to_qcolor
from .apple_button import AppleCompactButton, AppleIconButton
from .chip import ChipGroup

_COLUMNS = 4
_VISIBLE_ROWS = 3.4  # 放不下时露出下一行的一截，看得出还能往下滚
_RING = 4  # 缩略图四周留给选中框的宽度：框 2 像素，和图之间空 2 像素
_NAME_HEIGHT = 20
_PAD = px(SPACING_MD)  # 卡片和窗口的内边距，缩略图的左边上下对齐
_PICTURE = FILTER_CARD_HEIGHT - 2 * _PAD
_CHEVRON = 16
_CLEAR = 24
_SHADOW = 12  # 窗口左右和下面留给阴影的宽度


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


class _TileDelegate(QStyledItemDelegate):
    """一格滤镜：方形缩略图，下面一行名字。横图竖图都裁成同样大小，名字的位置不随照片变。"""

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
        picture = frame.adjusted(_RING, _RING, -_RING, -_RING)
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


class FilterCard(QPushButton):
    """当前滤镜：缩略图、名字、强度，和去掉滤镜的按钮；选中态表示下拉窗口开着。"""

    cleared = Signal()

    def __init__(self, strength, parent=None):
        super().__init__(parent)
        self.setObjectName("filterCard")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(FILTER_CARD_HEIGHT)
        self._image, self._name, self._detail = None, "", ""
        # 上一行是名字，右边是去掉按钮和箭头；下一行是强度。文字和箭头自己画，点在上面就是点卡片
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_PAD + _PICTURE + _PAD, _PAD, _PAD, _PAD)
        layout.setSpacing(0)
        top = QHBoxLayout()
        top.addStretch()
        self.clear_button = AppleIconButton(themed_icon("x"), _CLEAR, self)
        self.clear_button.setIconSize(QSize(14, 14))
        self.clear_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clear_button.clicked.connect(self.cleared)
        top.addWidget(self.clear_button)
        top.addSpacing(px(SPACING_XS) + _CHEVRON)
        layout.addLayout(top, 1)
        self._strength = strength
        strength.setParent(self)
        strength.setCursor(Qt.CursorShape.ArrowCursor)
        layout.addWidget(strength, 1)

    def set_image(self, image):
        self._image = image
        self.update()

    def set_content(self, image, name, detail, has_filter):
        self._image, self._name, self._detail = image, name, detail
        self._strength.setVisible(has_filter)
        self.clear_button.setVisible(has_filter)
        self.setAccessibleName(name)
        self.setAccessibleDescription(detail)
        self.update()

    def hitButton(self, pos) -> bool:
        return not (self._strength.isVisible() and self._strength.geometry().contains(pos)) and super().hitButton(pos)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        tokens = get_theme_tokens()
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        _draw_picture(painter, QRectF(_PAD, _PAD, _PICTURE, _PICTURE), self._image)
        row = _PICTURE // 2
        empty = self._strength.isHidden()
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


class _CategoryRow(QScrollArea):
    """一行分类标签；放不下时横着滚，不折行。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("filterCategories")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(CONTROL_HEIGHT_COMPACT)
        self.chips = ChipGroup(parent=self)
        self.chips.layout().setSpacing(px(SPACING_XS))
        self.chips.current_changed.connect(lambda key: self.ensureWidgetVisible(self.chips.chip(key), px(SPACING_SM), 0))
        self.setWidget(self.chips)

    def wheelEvent(self, event) -> None:
        bar, delta = self.horizontalScrollBar(), event.angleDelta()
        bar.setValue(bar.value() - (delta.y() or delta.x()) // 2)
        event.accept()


class FilterBrowser(QFrame):
    """下拉窗口：一行分类和导入，下面是滤镜缩略图。盖在面板上，不把下面的控件往下推。

    顶上留出卡片的位置。开着时点窗口以外的地方就发出 dismissed，那一下点击照常生效；按 Esc 也一样。"""

    picked = Signal(str)
    menu_requested = Signal(str, QPoint)
    category_changed = Signal()
    import_requested = Signal()
    dismissed = Signal()
    viewport_resized = Signal()

    def __init__(self, parent, thumbnail):
        super().__init__(parent)
        self.setObjectName("filterBrowser")
        layout = QVBoxLayout(self)
        # 底边只留一点：还能往下滚时图片一直铺到窗口底，不露出一条空白
        layout.setContentsMargins(_SHADOW + 1, FILTER_CARD_HEIGHT + px(SPACING_SM), _SHADOW + 1, _SHADOW + 1)
        layout.setSpacing(px(SPACING_XS))

        header = QHBoxLayout()
        header.setContentsMargins(_PAD, 0, px(SPACING_XS), 0)
        header.setSpacing(0)
        self._title = QLabel(self)
        self._title.setObjectName("filterTitle")
        header.addWidget(self._title, 1)
        self._categories = _CategoryRow(self)
        self._category_items = None
        self._categories.chips.current_changed.connect(lambda _key: self.category_changed.emit())
        header.addWidget(self._categories, 1)
        self.more_button = AppleIconButton(themed_icon("dots"), CONTROL_HEIGHT_COMPACT, self)
        self.more_button.clicked.connect(self._on_more)
        header.addWidget(self.more_button)
        self.import_button = AppleCompactButton(parent=self)
        self.import_button.clicked.connect(self.import_requested)
        header.addWidget(self.import_button)
        layout.addLayout(header)

        self.tiles = QListWidget(self)
        self.tiles.setObjectName("filterList")
        self.tiles.setViewMode(QListWidget.ViewMode.IconMode)
        self.tiles.setMovement(QListWidget.Movement.Static)
        self.tiles.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.tiles.setWrapping(True)
        self.tiles.setItemDelegate(_TileDelegate(self.tiles, thumbnail))
        self.tiles.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.tiles.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tiles.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tiles.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.tiles.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.tiles.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tiles.customContextMenuRequested.connect(self._on_context_menu)
        self.tiles.itemClicked.connect(lambda item: self.picked.emit(item.data(Qt.ItemDataRole.UserRole)))
        self.tiles.itemDoubleClicked.connect(self._on_double_clicked)
        tiles = QHBoxLayout()
        # 选中框伸到缩略图外面，格子左右各少留一个框的宽度
        tiles.setContentsMargins(_PAD - _RING, 0, px(SPACING_XS), 0)
        tiles.addWidget(self.tiles)
        layout.addLayout(tiles, 1)

        # 滚动条放在右边的空白里，列表自己的藏起来：格子左右对称，滚动条出现时也不重排
        inner = self.tiles.verticalScrollBar()
        self._bar = QScrollBar(Qt.Orientation.Vertical, self)
        self._bar.hide()
        inner.rangeChanged.connect(self._sync_bar)
        inner.valueChanged.connect(self._bar.setValue)
        self._bar.valueChanged.connect(inner.setValue)
        self.hide()

    def category(self) -> str:
        return self._categories.chips.current()

    def set_category(self, key: str) -> None:
        self._categories.chips.set_current(key)

    def set_categories(self, items, current) -> None:
        """分类 [(键, 名字), ...]，第一个是全部；只有一类滤镜时只写它的名字。"""
        if items != self._category_items:
            self._category_items = items
            self._categories.chips.set_items(items)
        self._categories.chips.set_current(current)
        self._title.setText(items[-1][1])
        self._title.setVisible(len(items) <= 2)
        self._categories.setVisible(len(items) > 2)

    def set_tiles(self, tiles) -> None:
        """滤镜 [(编号, 名字), ...]。"""
        self.tiles.clear()
        for entry_id, name in tiles:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, entry_id)
            item.setToolTip(name)
            self.tiles.addItem(item)

    def tile_ids(self) -> list[str]:
        """列表里的滤镜编号，看得见的在前。"""
        view = self.tiles.viewport().rect()
        items = [self.tiles.item(index) for index in range(self.tiles.count())]
        items.sort(key=lambda item: not view.intersects(self.tiles.visualItemRect(item)))
        return [item.data(Qt.ItemDataRole.UserRole) for item in items]

    def select(self, entry_id) -> None:
        """选中这个编号的滤镜；None 是都不选。已经选中时不动，列表留在滚到的地方。"""
        current = self.tiles.currentItem()
        if current is None or current.data(Qt.ItemDataRole.UserRole) != entry_id:
            self.tiles.clearSelection()
            self.tiles.setCurrentItem(None)
            for index in range(self.tiles.count()):
                item = self.tiles.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == entry_id:
                    self.tiles.setCurrentItem(item)
        self.more_button.setVisible(self.tiles.currentItem() is not None)

    def scroll_to(self, entry_id) -> None:
        for index in range(self.tiles.count()):
            item = self.tiles.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == entry_id:
                self.tiles.scrollToItem(item)
                return

    def place(self, card, bottom) -> None:
        """从卡片的位置往下铺：和卡片一样宽，高度够放下滤镜就行，最多到 bottom。"""
        around = self.sizeHint().height() - self.tiles.sizeHint().height()
        # 列表比各列总宽多几个像素，不折行
        width = card.width() - 2 * (_PAD - _RING) - 2
        grid = _TileDelegate.tile_size(max(1, width // _COLUMNS))
        if grid != self.tiles.gridSize():
            self.tiles.setGridSize(grid)
        rows = min(_VISIBLE_ROWS, -(-self.tiles.count() // _COLUMNS))
        height = around + int(rows * grid.height())
        limit = max(around, bottom + _SHADOW - card.top())
        self.setGeometry(card.left() - _SHADOW, card.top(), card.width() + 2 * _SHADOW, min(height, limit))
        self._place_bar()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_bar()

    def wheelEvent(self, event) -> None:
        event.accept()

    def _place_bar(self) -> None:
        width = self._bar.sizeHint().width()
        self._bar.setGeometry(self._body().right() - width, self.tiles.y(), width, self.tiles.height())

    def _sync_bar(self, minimum, maximum) -> None:
        inner = self.tiles.verticalScrollBar()
        self._bar.setRange(minimum, maximum)
        self._bar.setPageStep(inner.pageStep())
        self._bar.setSingleStep(inner.singleStep())
        self._bar.setValue(inner.value())
        self._bar.setVisible(maximum > minimum)
        self._place_bar()

    def _body(self) -> QRect:
        """去掉四周的阴影，窗口本身的范围。"""
        return self.rect().adjusted(_SHADOW, 0, -_SHADOW, -_SHADOW)

    def paintEvent(self, event) -> None:
        """阴影用一圈圈变淡的线画：挂 QGraphicsEffect 时拖强度每一下都要把整个窗口重新模糊一遍。"""
        tokens = get_theme_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipRect(event.rect())
        body = QRectF(self._body()).adjusted(.5, .5, -.5, -.5)
        radius = px(RADIUS_PANEL)
        shadow = to_qcolor(tokens["shadow"])
        strength = shadow.alphaF()
        for spread in range(1, _SHADOW):
            shadow.setAlphaF(strength * .35 * (1 - spread / _SHADOW) ** 2)
            painter.setPen(QPen(shadow, 1.5))
            painter.drawRoundedRect(body.adjusted(-spread, _SHADOW * 2 - spread, spread, spread), radius + spread, radius + spread)
        painter.setPen(to_qcolor(tokens["hairline_solid"]))
        painter.setBrush(to_qcolor(tokens["page"]))
        painter.drawRoundedRect(body, radius, radius)
        painter.fillRect(QRectF(body.left() + _PAD, FILTER_CARD_HEIGHT - 1, body.width() - 2 * _PAD, 1),
                         to_qcolor(tokens["hairline"]))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        current = self.tiles.currentItem()
        if current is not None:
            self.tiles.scrollToItem(current)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        QApplication.instance().removeEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            inside = self._body().contains(self.mapFromGlobal(event.globalPosition().toPoint()))
            # 菜单和对话框是另外的窗口，在里面点不算点了外面
            if not inside and isinstance(watched, QWidget) and watched.window() is self.window():
                self.dismissed.emit()
        elif (event.type() == QEvent.Type.KeyPress
              and QApplication.activeWindow() is self.window() and QApplication.activePopupWidget() is None):
            if event.key() == Qt.Key.Key_Escape:
                self.dismissed.emit()
                return True
            if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and self.tiles.hasFocus() and self.tiles.currentItem() is not None):
                self.picked.emit(self.tiles.currentItem().data(Qt.ItemDataRole.UserRole))
                return True
        elif (event.type() == QEvent.Type.Resize and isinstance(watched, QWidget)
              and watched is not self.parentWidget() and watched.isAncestorOf(self)):
            self.viewport_resized.emit()
        return super().eventFilter(watched, event)

    def _on_double_clicked(self, item) -> None:
        self.picked.emit(item.data(Qt.ItemDataRole.UserRole))
        self.dismissed.emit()

    def _on_context_menu(self, position) -> None:
        item = self.tiles.itemAt(position)
        if item is not None:
            self.menu_requested.emit(item.data(Qt.ItemDataRole.UserRole), self.tiles.viewport().mapToGlobal(position))

    def _on_more(self) -> None:
        item = self.tiles.currentItem()
        if item is not None:
            self.menu_requested.emit(item.data(Qt.ItemDataRole.UserRole),
                                     self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))
