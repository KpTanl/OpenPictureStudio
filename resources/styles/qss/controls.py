"""通用控件：轻提示、滚动区与滚动条、进度条、悬停提示、标签页、滑块、分隔条和状态文字。"""

from __future__ import annotations

from resources.styles.theme_variables import (FONT_SIZE_BODY, FONT_SIZE_CAPTION, RADIUS_CONTROL, RADIUS_SMALL,
                                              SCROLLBAR_MIN_LEN, SCROLLBAR_SIZE, SPACING_MD, SPACING_SM)


def rules(t: dict) -> str:
    return f"""
/* 轻提示：与界面反色的一句话 */
QLabel#toast {{
    background-color: {t["text_primary"]};
    color: {t["surface"]};
    border-radius: {RADIUS_CONTROL};
    padding: {SPACING_SM} {SPACING_MD};
}}

QScrollArea#imageScrollArea,
QScrollArea#imageScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea#imageScrollArea::viewport,
QScrollArea#studioScrollArea,
QScrollArea#studioScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea#studioScrollArea::viewport {{
    background-color: {t["canvas"]};
    border: none;
}}

QScrollArea {{
    border: none;
    background-color: {t["surface"]};
}}

QScrollArea::viewport {{
    background-color: {t["surface"]};
    border: none;
}}

QScrollArea > QWidget {{
    background-color: {t["surface"]};
    border: none;
}}

QScrollBar:vertical {{
    background: transparent;
    width: {SCROLLBAR_SIZE};
    margin: 2px;
    border-radius: 3px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: {SCROLLBAR_SIZE};
    margin: 2px;
    border-radius: 3px;
}}

QScrollBar::handle:vertical,
QScrollBar::handle:horizontal {{
    background: {t["track"]};
    border-radius: 3px;
}}

QScrollBar::handle:vertical {{
    min-height: {SCROLLBAR_MIN_LEN};
}}

QScrollBar::handle:horizontal {{
    min-width: {SCROLLBAR_MIN_LEN};
}}

QScrollBar::handle:vertical:hover,
QScrollBar::handle:horizontal:hover {{
    background: {t["track_hover"]};
}}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
    height: 0px;
}}

QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical,
QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {{
    background: none;
}}

/* 进度条：显示文字时文字在条内；不显示文字时为细条，进度与占用共用 */
QProgressBar {{
    border: none;
    border-radius: {RADIUS_SMALL};
    text-align: center;
    background-color: {t["track"]};
    color: {t["text_primary"]};
    min-height: 20px;
}}

QProgressBar::chunk {{
    background-color: {t["accent"]};
    border-radius: {RADIUS_SMALL};
}}

QProgressBar[textVisible="false"] {{
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
}}

QProgressBar[textVisible="false"]::chunk {{
    border-radius: 3px;
}}

/* 悬停提示：与界面反色。Qt 会把边框与水平内边距再算进四周的留白，这里的 2px 实际得到上下 5px、左右 7px */
QToolTip {{
    background-color: {t["text_primary"]};
    color: {t["surface"]};
    border: 1px solid {t["text_primary"]};
    padding: 0px 2px;
    font-size: {FONT_SIZE_CAPTION};
}}

QTabWidget::pane {{
    border: none;
    background-color: transparent;
}}

QTabBar {{
    background-color: {t["well"]};
    qproperty-drawBase: 0;
    border: 1px solid {t["hairline"]};
    border-radius: {RADIUS_CONTROL};
    padding: 2px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {t["text_caption"]};
    border: 1px solid transparent;
    border-radius: {RADIUS_SMALL};
    padding: 5px 16px;
    margin: 1px 2px;
    font-weight: 400;
    font-size: {FONT_SIZE_BODY};
}}

QTabBar::tab:selected {{
    background-color: {t["page"]};
    color: {t["text_primary"]};
    border: 1px solid {t["hairline"]};
    font-weight: 600;
}}

QTabBar::tab:!selected:hover {{
    background-color: {t["control"]};
    color: {t["text_secondary"]};
}}

QSlider::groove:horizontal {{
    border: none;
    height: 4px;
    background: {t["track"]};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {t["accent"]};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 8px;
    background-color: {t["knob"]};
    border: 1px solid {t["knob_border"]};
}}

QSlider::handle:horizontal:hover {{
    border-color: {t["accent"]};
}}

QSlider::handle:horizontal:pressed {{
    background-color: {t["knob_pressed"]};
}}

QLabel#mixerChannelTitle {{
    color: {t["text_primary"]};
    font-weight: 600;
}}

QSplitter#mainSplitter::handle {{
    background-color: {t["hairline_solid"]};
    height: 2px;
}}

QSplitter::handle {{
    background-color: {t["hairline_solid"]};
}}

QSplitter::handle:hover {{
    background-color: {t["accent"]};
}}

QLabel#imageViewerLabel {{
    background-color: {t["canvas"]};
}}

QLabel#statusError {{
    color: {t["danger"]};
}}

QLabel#statusWarning {{
    color: {t["warning"]};
}}
"""
