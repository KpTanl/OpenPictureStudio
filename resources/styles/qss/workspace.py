"""工作区：顶栏、菜单、步进器、工具栏与侧栏、分组标题、管理页、画布工具条、蒙版、胶片条、滤镜列表和照片信息栏。"""

from __future__ import annotations

from resources.styles.theme_variables import (CANVAS_TOOLBAR_HEIGHT, COMPACT_INNER, CONTROL_INNER, FONT_SIZE_BODY,
                                              FONT_SIZE_CAPTION, FONT_SIZE_TITLE, RADIUS_CONTROL, RADIUS_PANEL,
                                              RADIUS_SMALL, SCROLLBAR_MIN_LEN, SPACING_MD)


def rules(t: dict) -> str:
    return f"""
/* 顶栏：与侧栏同一层底色，下沿一条细线 */
QWidget#topBar {{
    background-color: {t["surface"]};
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QFrame#topBarSeparator {{
    background-color: {t["hairline_solid"]};
    border: none;
}}

QWidget#windowNotices {{
    background-color: {t["surface"]};
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QMenu,
QMenu#appleMenu {{
    background-color: {t["surface"]};
    color: {t["text_primary"]};
    border: 1px solid {t["hairline"]};
    border-radius: {RADIUS_PANEL};
    padding: 6px;
}}

QMenu::item,
QMenu#appleMenu::item {{
    padding: 6px {SPACING_MD};
    border-radius: {RADIUS_SMALL};
    margin: 1px 2px;
    font-weight: 400;
}}

QMenu::item:selected,
QMenu#appleMenu::item:selected {{
    background-color: {t["control"]};
    color: {t["text_primary"]};
}}

QMenu::item:disabled,
QMenu#appleMenu::item:disabled {{
    color: {t["text_disabled"]};
}}

QMenu::separator,
QMenu#appleMenu::separator {{
    height: 1px;
    background-color: {t["hairline"]};
    margin: 4px 6px;
}}

/* 步进器：数值居中，两侧是减与加 */
QSpinBox#appleStepper {{
    background-color: {t["page"]};
    color: {t["text_primary"]};
    border: 1px solid {t["control_border"]};
    border-radius: {RADIUS_CONTROL};
    padding: 0 30px;
    font-weight: 600;
    min-height: {CONTROL_INNER};
}}

QSpinBox#appleStepper:hover {{
    border-color: {t["text_caption"]};
}}

QSpinBox#appleStepper:focus {{
    border-color: {t["accent"]};
}}

QSpinBox#appleStepper:disabled {{
    background-color: {t["surface"]};
    color: {t["text_disabled"]};
    border-color: {t["hairline_solid"]};
}}

QLabel#toggleDescription {{
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
}}

QFrame#toolSidebarFooter {{
    background-color: transparent;
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
}}

QFrame#toggleSection {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QLabel#stepTitle {{
    color: {t["text_secondary"]};
    font-size: {FONT_SIZE_CAPTION};
    font-weight: 600;
}}

QToolBar {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
    margin: 0px;
    padding: 4px 12px;
    spacing: 6px;
}}

QToolBar::separator {{
    background-color: {t["hairline_solid"]};
    width: 1px;
    height: 16px;
    margin: 5px 6px;
}}

/* 工具栏：编辑工作区最左侧的一列入口，与顶栏同一层底色，右沿一条细线 */
QFrame#toolRail {{
    background-color: {t["surface"]};
    border-right: 1px solid {t["hairline_solid"]};
}}

/* 编辑工作区的右侧栏：与顶栏同一层底色，左沿一条细线；里面的工具面板容器不再另画底色 */
QFrame#editSidebar {{
    background-color: {t["surface"]};
    border-left: 1px solid {t["hairline_solid"]};
}}

QWidget#toolSidebar,
QWidget#toolSidebarHeader {{
    background-color: transparent;
    border: none;
}}

QLabel#toolSidebarTitle {{
    font-size: {FONT_SIZE_BODY};
    font-weight: 600;
    color: {t["text_primary"]};
}}

QFrame#toolSidebarSepTop {{
    background-color: {t["hairline_solid"]};
    border: none;
    height: 1px;
}}

QScrollArea#toolSidebarScrollArea,
QScrollArea#toolSidebarScrollArea > QWidget,
QScrollArea#toolSidebarScrollArea::viewport {{
    background-color: transparent;
    border: none;
}}

QStackedWidget#toolSidebarStack,
QStackedWidget#toolSidebarStack > QWidget {{
    background-color: transparent;
    border: none;
}}

/* 分组标题 (CollapsibleCard)：不套卡片，分组之间以细线分隔 */
QFrame#collapsibleCard {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QWidget#collapsibleContent {{
    background-color: transparent;
}}


QWidget#managementNavigation {{
    background-color: {t["surface"]};
}}

QWidget#managementDetail,
QWidget#managementContent {{
    background-color: {t["page"]};
}}

QFrame#managementActions {{
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
}}

QFrame#managementInfoRow {{
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
}}

QLabel#managementTitle {{
    font-size: {FONT_SIZE_TITLE};
    font-weight: 600;
}}

QLabel#managementSubheading {{
    font-size: {FONT_SIZE_BODY};
    font-weight: 600;
}}

QLabel#managementCaption,
QLabel#managementGroupTitle,
QLabel#managementValue {{
    font-size: {FONT_SIZE_CAPTION};
    color: {t["text_caption"]};
}}

QLabel#managementGroupTitle {{
    font-weight: 600;
}}

QLabel#managementValue {{
    color: {t["text_secondary"]};
}}

QWidget#managementPage QSplitter::handle {{
    background-color: {t["hairline_solid"]};
}}

/* 底部工具条：浮在画布下沿的胶囊，阴影由组件按主题设置 */
QFrame#canvasToolbar {{
    background-color: {t["surface"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {CANVAS_TOOLBAR_HEIGHT // 2}px;
}}

/* 蒙版：画布下沿的工具条与蒙版页里的小标题、说明 */
QFrame#maskToolBar {{
    background-color: {t["surface"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QLabel#maskToolTitle,
QLabel#maskDetailTitle {{
    font-weight: 600;
}}

QLabel#maskDetailTitle {{
    font-size: {FONT_SIZE_TITLE};
}}

QLabel#maskSectionTitle {{
    font-size: {FONT_SIZE_CAPTION};
    font-weight: 600;
    color: {t["text_secondary"]};
}}

QLabel#maskCaption {{
    font-size: {FONT_SIZE_CAPTION};
    color: {t["text_caption"]};
}}

QFrame#canvasToolbarSeparator {{
    background-color: {t["hairline_solid"]};
    border: none;
}}

QLineEdit#canvasZoomReadout {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS_SMALL};
    color: {t["text_primary"]};
    font-weight: 600;
    padding: 0px;
    min-height: {COMPACT_INNER};
}}

QLineEdit#canvasZoomReadout:hover {{
    background-color: {t["control"]};
}}

QLineEdit#canvasZoomReadout:focus {{
    background-color: {t["page"]};
    border-color: {t["accent"]};
}}

QLineEdit#canvasZoomReadout:disabled {{
    color: {t["text_disabled"]};
}}

/* 胶片条：与顶栏同一层底色，上沿一条细线；位置条就是缩略图下面的细滚动条 */
ThumbnailPanel {{
    background-color: {t["surface"]};
    border-top: 1px solid {t["hairline_solid"]};
}}

/* 通用列表规则带内边距与圆角，这里清零，否则缩略图的可用高度会少一截 */
ThumbnailPanel QListWidget,
ThumbnailPanel QListWidget::viewport {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
    margin: 0px;
    outline: none;
}}

ThumbnailPanel QListWidget::item {{
    background-color: transparent;
    border: 2px solid transparent;
    border-radius: {RADIUS_SMALL};
    padding: 1px;
}}

ThumbnailPanel QListWidget::item:hover {{
    background-color: {t["control"]};
}}

ThumbnailPanel QListWidget::item:selected {{
    background-color: {t["accent_soft"]};
    border-color: {t["accent"]};
}}

QLabel#filterTitle {{
    color: {t["text_secondary"]};
    font-size: {FONT_SIZE_CAPTION};
    font-weight: 600;
}}

QScrollArea#filterCategories,
QScrollArea#filterCategories > QWidget,
QScrollArea#filterCategories > QWidget > QWidget {{
    background-color: transparent;
    border: none;
}}

QListWidget#filterList,
QListWidget#filterList::viewport {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
    margin: 0px;
    outline: none;
}}

QScrollBar#thumbnailHorizontalScrollBar:horizontal {{
    height: 3px;
    margin: 0px;
    border: none;
    border-radius: 1px;
    background: {t["track"]};
}}

QScrollBar#thumbnailHorizontalScrollBar::handle:horizontal {{
    background: {t["text_caption"]};
    min-width: {SCROLLBAR_MIN_LEN};
    border-radius: 1px;
}}

QScrollBar#thumbnailHorizontalScrollBar::handle:horizontal:hover,
QScrollBar#thumbnailHorizontalScrollBar::handle:horizontal:pressed {{
    background: {t["accent"]};
}}

QScrollBar#thumbnailHorizontalScrollBar::add-page:horizontal,
QScrollBar#thumbnailHorizontalScrollBar::sub-page:horizontal {{
    background: transparent;
}}

QLabel#filmstripCurrent {{
    color: {t["text_primary"]};
    font-weight: 600;
}}

QLabel#filmstripTotal {{
    color: {t["text_secondary"]};
}}

/* 照片信息栏：与顶栏同一层底色，左沿一条细线；内部不套卡片，分组之间用细线 */
QFrame#infoSidebar {{
    background-color: {t["surface"]};
    border-left: 1px solid {t["hairline_solid"]};
}}

QFrame#infoSidebar[floating="true"],
QFrame#editSidebar[floating="true"] {{
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QScrollArea#infoSidebarScroll,
QScrollArea#infoSidebarScroll > QWidget#qt_scrollarea_viewport,
QWidget#infoSidebarContent {{
    background-color: transparent;
    border: none;
}}

QLabel#infoSidebarTitle {{
    color: {t["text_primary"]};
    font-size: {FONT_SIZE_TITLE};
    font-weight: 600;
}}

QLabel#photoInfoName,
QLabel#photoInfoQuadValue {{
    color: {t["text_primary"]};
    font-weight: 600;
}}

QLabel#photoInfoTime {{
    color: {t["text_secondary"]};
}}

QLabel#photoInfoGroup,
QLabel#photoInfoQuadLabel {{
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
}}

QLabel#photoInfoGroup {{
    font-weight: 600;
}}

QLabel#photoInfoFieldName {{
    color: {t["text_caption"]};
}}

QLabel#photoInfoValue {{
    color: {t["text_primary"]};
}}

QTextEdit#photoInfoLongValue,
QTextEdit#photoInfoLongValue:focus {{
    background-color: transparent;
    color: {t["text_primary"]};
    border: none;
    border-radius: 0px;
    padding: 0px;
}}

QFrame#photoInfoRule {{
    background-color: {t["hairline_solid"]};
    border: none;
}}
"""
