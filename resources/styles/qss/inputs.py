"""提示条与空状态，以及输入：输入框、参数名与数值框、下拉列表、数值框箭头和表头。"""

from __future__ import annotations

from resources.styles.theme_variables import (COMBO_DROPDOWN_WIDTH, FONT_SIZE_BODY, FONT_SIZE_TITLE, INPUT_INNER,
                                              RADIUS_CONTROL, RADIUS_PANEL, RADIUS_SMALL, SPACING_MD, SPACING_SM,
                                              SPACING_XS)


def rules(t: dict) -> str:
    return f"""
/* 提示条：警告与信息两种 */
QFrame#noticeBar {{
    border: none;
    border-radius: {RADIUS_CONTROL};
}}

QFrame#noticeBar[kind="warning"] {{
    background-color: {t["warning_surface"]};
}}

QFrame#noticeBar[kind="info"] {{
    background-color: {t["accent_soft"]};
}}

QLabel#noticeBarText {{
    color: {t["text_primary"]};
}}

/* 空状态：居中的图标、一句话与操作 */
QWidget#emptyState[onCanvas="true"] {{
    background-color: {t["canvas"]};
}}

QLabel#emptyStateTitle {{
    color: {t["text_primary"]};
    font-size: {FONT_SIZE_TITLE};
    font-weight: 600;
}}

QLabel#emptyStateText {{
    color: {t["text_caption"]};
}}

QDialogButtonBox {{
    background-color: transparent;
    border: none;
    spacing: 8px;
}}

QLineEdit,
QSpinBox,
QDoubleSpinBox,
QComboBox,
QTextEdit,
QListWidget,
QTableWidget {{
    background-color: {t["page"]};
    color: {t["text_primary"]};
    border-radius: {RADIUS_CONTROL};
    padding: {SPACING_XS} {SPACING_MD};
}}

QLineEdit,
QSpinBox,
QDoubleSpinBox,
QComboBox {{
    border: 1px solid {t["control_border"]};
}}

QTextEdit,
QListWidget,
QTableWidget {{
    border: 1px solid {t["hairline"]};
}}

QLineEdit:focus,
QSpinBox:focus,
QDoubleSpinBox:focus,
QComboBox:focus,
QTextEdit:focus {{
    border: 1px solid {t["accent"]};
}}

QLineEdit:disabled,
QSpinBox:disabled,
QDoubleSpinBox:disabled,
QComboBox:disabled {{
    border-color: {t["hairline"]};
}}

QTreeWidget#batchFieldList::indicator:unchecked {{
    border: 1px solid {t["control_border"]};
    border-radius: 4px;
    background: transparent;
}}

QTreeWidget#batchFieldList::indicator:unchecked:hover {{
    border-color: {t["text_caption"]};
}}

QLabel#parameterLabel {{
    color: {t["text_secondary"]};
}}

QLabel#parameterLabel[adjusted="true"] {{
    color: {t["text_primary"]};
}}

QLabel#parameterLabel:disabled {{
    color: {t["text_disabled"]};
}}

QLineEdit#sliderValueEdit[adjusted="true"] {{
    color: {t["accent"]};
    font-weight: 600;
}}

QLineEdit#sliderValueEdit:disabled {{
    color: {t["text_disabled"]};
}}

QLineEdit#sliderValueEdit {{
    background-color: transparent;
    color: {t["text_secondary"]};
    border: 1px solid transparent;
    border-radius: {RADIUS_SMALL};
    padding: 1px 3px;
    min-height: 18px;
    font-size: {FONT_SIZE_BODY};
}}

QLineEdit#sliderValueEdit:hover {{
    border: 1px solid {t["accent"]};
    background-color: {t["control"]};
}}

QLineEdit#sliderValueEdit:focus {{
    border: 1px solid {t["accent"]};
    background-color: {t["page"]};
    color: {t["text_primary"]};
}}

QLineEdit,
QSpinBox,
QDoubleSpinBox,
QComboBox {{
    min-height: {INPUT_INNER};
}}

QComboBox:hover {{
    background-color: {t["control"]};
    border-color: {t["accent"]};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: {COMBO_DROPDOWN_WIDTH};
    border: none;
    background-color: transparent;
}}

QComboBox::drop-down:hover {{
    background-color: transparent;
}}

QComboBox::down-arrow {{
    image: none;
    border: 4px solid transparent;
    border-top-color: {t["text_caption"]};
    margin-top: 3px;
}}

QComboBox QAbstractItemView {{
    background-color: {t["surface"]};
    color: {t["text_primary"]};
    selection-background-color: {t["accent"]};
    selection-color: {t["on_accent"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
    padding: 4px;
    outline: 0px;
}}

QComboBox QAbstractItemView::item {{
    min-height: 26px;
    padding: 4px 10px;
    border-radius: {RADIUS_SMALL};
    margin: 1px 3px;
}}

QComboBox QAbstractItemView::item:hover {{
    background-color: {t["control"]};
}}

QComboBox QAbstractItemView::item:selected {{
    background-color: {t["accent"]};
    color: {t["on_accent"]};
}}

QSpinBox::up-button,
QSpinBox::down-button,
QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: 0px;
}}

QSpinBox::up-arrow,
QSpinBox::down-arrow,
QDoubleSpinBox::up-arrow,
QDoubleSpinBox::down-arrow {{
    width: 0px;
    height: 0px;
    image: none;
}}

QHeaderView::section {{
    background-color: {t["surface"]};
    color: {t["text_primary"]};
    border: 1px solid {t["hairline_solid"]};
    padding: {SPACING_SM};
    font-weight: 600;
}}
"""
