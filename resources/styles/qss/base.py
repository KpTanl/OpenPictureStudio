"""基础控件与对话框：字体与底色、对话框文字、设置窗口、列表框、图库、画面区、快捷键录入框和分组框。"""

from __future__ import annotations

from resources.styles.theme_variables import (FONT_FAMILY, FONT_FAMILY_MONO, FONT_SIZE_BODY, FONT_SIZE_CAPTION,
                                              FONT_SIZE_PAGE_TITLE, FONT_SIZE_TITLE, RADIUS_CONTROL, RADIUS_PANEL,
                                              SPACING_LG, SPACING_MD, SPACING_SM, SPACING_XS)


def rules(t: dict) -> str:
    return f"""
QWidget {{
    font-family: {FONT_FAMILY};
    font-size: {FONT_SIZE_BODY};
    color: {t["text_primary"]};
}}

QMainWindow {{
    background-color: {t["surface"]};
}}

QDialog {{
    background-color: {t["surface"]};
    border: none;
    border-radius: 0px;
}}

QLabel {{
    background-color: transparent;
    color: {t["text_primary"]};
}}

QLabel#dialogTitle {{
    color: {t["text_primary"]};
    font-size: {FONT_SIZE_TITLE};
    font-weight: 600;
    padding: {SPACING_XS} 0 {SPACING_SM} 0;
}}

/* 消息与进度对话框：标题下是正文，再下是字号小一档的补充说明 */
QLabel#dialogMessage,
QLabel#usageBarText {{
    color: {t["text_secondary"]};
}}

QLabel#dialogDetail {{
    color: {t["text_caption"]};
}}

QLabel#dialogDetail,
QLabel#usageBarText {{
    font-size: {FONT_SIZE_CAPTION};
}}

/* 设置窗口：左侧导航与顶栏同一层底色，右沿一条细线；右侧是页面底色上的表单行 */
QFrame#settingsNavigation {{
    background-color: {t["surface"]};
    border: none;
    border-right: 1px solid {t["hairline_solid"]};
}}

QWidget#settingsPage {{
    background-color: {t["page"]};
}}

QLabel#settingsPageTitle {{
    font-size: {FONT_SIZE_PAGE_TITLE};
    font-weight: 600;
}}

QLabel#settingSectionTitle {{
    font-weight: 600;
    padding-bottom: {SPACING_SM};
}}

QFrame#settingRow {{
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
}}

QLabel#settingRowDescription,
QLabel#settingRowMessage {{
    font-size: {FONT_SIZE_CAPTION};
    color: {t["text_caption"]};
}}

QLabel#settingRowValue {{
    color: {t["text_secondary"]};
}}

QLabel#settingRowTitle:disabled,
QLabel#settingRowDescription:disabled {{
    color: {t["text_disabled"]};
}}

QLabel#settingRowMessage[kind="warning"] {{
    color: {t["warning"]};
}}

QLabel#settingRowMessage[kind="error"] {{
    color: {t["danger"]};
}}

QLabel#settingRowMessage[kind="success"] {{
    color: {t["success"]};
}}

QLabel#settingRowPath {{
    font-family: {FONT_FAMILY_MONO};
    font-size: {FONT_SIZE_CAPTION};
    color: {t["text_secondary"]};
}}

/* 列表框：对话框里的圆角列表；表头放全选与已选数量，条目之间是内缩的细线 */
QFrame#listBox {{
    background-color: {t["page"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QFrame#listBox QScrollArea,
QFrame#listBox QScrollArea > QWidget,
QFrame#listBox QScrollArea::viewport {{
    background-color: transparent;
    border: none;
}}

QFrame#listBoxHeader {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QFrame#listBox QFrame#settingRow[first="true"] {{
    border-top: none;
}}

/* 图库：三栏之间一条细线；照片表没有网格，行之间是细线，选中行为强调色浅底 */
QSplitter#librarySplitter::handle {{
    background-color: {t["hairline_solid"]};
}}

QWidget#libraryPane QScrollArea,
QWidget#libraryPane QScrollArea > QWidget,
QWidget#libraryPane QScrollArea::viewport,
QScrollArea#libraryRules,
QScrollArea#libraryRules > QWidget,
QScrollArea#libraryRules::viewport {{
    background-color: transparent;
    border: none;
}}

QFrame#libraryFooter {{
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
}}

QTableWidget#libraryTable {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
    outline: 0px;
    selection-background-color: transparent;
}}

QTableWidget#libraryTable::item {{
    padding: 0px {SPACING_SM};
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
}}

QTableWidget#libraryTable QHeaderView {{
    background-color: transparent;
    border: none;
}}

QTableWidget#libraryTable QHeaderView::section {{
    background-color: transparent;
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
    font-weight: 600;
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
    padding: {SPACING_SM} {SPACING_MD};
}}

/* 画面区：对话框里放照片或结果预览的圆角底板，里面的滚动区不另填底色 */
QFrame#previewWell {{
    background-color: {t["well"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QFrame#previewWell QScrollArea,
QFrame#previewWell QScrollArea > QWidget,
QFrame#previewWell QScrollArea::viewport {{
    background-color: transparent;
    border: none;
}}

/* 快捷键录入框：平时像输入框，录入中为强调色描边 */
QPushButton#shortcutEdit {{
    background-color: {t["page"]};
    color: {t["text_primary"]};
    border: 1px solid {t["control_border"]};
    border-radius: {RADIUS_CONTROL};
    padding: 0 {SPACING_MD};
    font-family: {FONT_FAMILY_MONO};
    font-weight: 400;
}}

QPushButton#shortcutEdit:hover {{
    border-color: {t["text_caption"]};
}}

QPushButton#shortcutEdit:focus {{
    border-color: {t["accent"]};
}}

QPushButton#shortcutEdit[state="empty"] {{
    color: {t["text_caption"]};
}}

QPushButton#shortcutEdit[state="recording"] {{
    background-color: {t["accent_soft"]};
    border-color: {t["accent"]};
    color: {t["accent"]};
}}

QPushButton#shortcutEdit:disabled {{
    border-color: {t["track"]};
}}

QLabel#mutedText {{
    color: {t["text_caption"]};
}}

QGroupBox {{
    color: {t["text_secondary"]};
    border: 1px solid {t["hairline"]};
    border-radius: {RADIUS_PANEL};
    margin-top: {SPACING_MD};
    padding-top: {SPACING_LG};
    background-color: {t["page"]};
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: {SPACING_MD};
    padding: 0 {SPACING_SM};
    color: {t["text_secondary"]};
}}
"""
