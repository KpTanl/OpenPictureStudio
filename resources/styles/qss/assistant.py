"""AI 助手：面板、输入框、消息、命令列表与改动卡片；末尾是编辑栈的一条规则。"""

from __future__ import annotations

from resources.styles.theme_variables import (FONT_SIZE_BODY, FONT_SIZE_CAPTION, FONT_SIZE_TITLE, RADIUS_PANEL,
                                              RADIUS_SMALL, SPACING_SM)


def rules(t: dict) -> str:
    return f"""
QFrame#assistantHeader {{
    background-color: {t["page"]};
    border: none;
    border-bottom: 1px solid {t["hairline_solid"]};
}}
QPushButton#appleDropDown[modelTitle="true"] {{
    font-size: {FONT_SIZE_TITLE};
    font-weight: 600;
    padding-left: 0px;
}}
QPushButton#assistantParameter {{
    border: 1px solid transparent;
    border-top-color: {t["hairline_solid"]};
    border-radius: 0px;
    padding: 0px;
    min-height: 0px;
    background: transparent;
}}
QPushButton#assistantParameter:hover {{
    background-color: {t["control"]};
}}
QPushButton#assistantParameter:pressed {{
    background-color: {t["well"]};
}}
QPushButton#assistantParameter[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}
QPushButton#appleGhostButton[danger="true"] {{
    color: {t["danger"]};
}}
QPushButton#appleGhostButton[danger="true"]:hover,
QPushButton#appleGhostButton[danger="true"]:pressed {{
    color: {t["danger"]};
}}
QPushButton#appleGhostButton[danger="true"]:disabled {{
    color: {t["text_disabled"]};
}}

/* AI 助手面板 */
QWidget#aiAssistantPanel,
QFrame#assistantWorkbench,
QWidget#assistantConversationList,
QScrollArea#assistantContextInspector,
QScrollArea#aiTranscript,
QWidget#aiMessages {{
    background: {t["surface"]};
    border: none;
}}

QFrame#aiComposer {{
    background: {t["page"]};
    border: 1px solid {t["control_border"]};
    border-radius: {RADIUS_PANEL};
}}

QFrame#aiComposer[focused="true"] {{
    border-color: {t["accent"]};
}}

QFrame#aiComposer:disabled {{
    border-color: {t["track"]};
}}

QPlainTextEdit#aiInput {{
    background: {t["page"]};
    border: none;
    padding: 0;
    font-size: {FONT_SIZE_BODY};
}}

QFrame#aiUserMessage {{
    background: {t["accent_soft"]};
    border: none;
    border-radius: {RADIUS_PANEL};
}}

/* 循环调整的自查消息：程序发出的一行说明，不用气泡 */
QFrame#aiLoopMessage {{
    background: transparent;
    border: none;
    border-top: 1px solid {t["hairline_solid"]};
    border-radius: 0;
}}

QFrame#aiLoopMessage QTextBrowser#assistantMessageBody {{
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
}}

QFrame#aiMessage,
QFrame#aiCandidate {{
    background: transparent;
    border: none;
}}

QFrame#aiMessage QLabel {{
    color: {t["text_secondary"]};
}}

QTextBrowser#assistantMessageBody {{
    background: transparent;
    color: {t["text_primary"]};
    border: none;
    padding: 0;
    font-size: {FONT_SIZE_BODY};
}}

QLabel#assistantMessageStatus {{
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
}}

QLabel#assistantMessageStatus[kind="error"] {{
    color: {t["danger"]};
}}

QFrame#assistantCommandMenu {{
    background: {t["page"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QListWidget#assistantCommandList {{
    background: transparent;
    border: none;
    padding: 0;
    color: {t["text_primary"]};
    font-size: {FONT_SIZE_BODY};
}}

QListWidget#assistantCommandList::item {{
    padding: 0 {SPACING_SM};
    border-radius: {RADIUS_SMALL};
}}

QListWidget#assistantCommandList::item:selected,
QListWidget#assistantCommandList::item:hover {{
    background: {t["control"]};
    color: {t["text_primary"]};
}}

QListWidget#assistantCommandList::item:disabled {{
    color: {t["text_disabled"]};
}}

QFrame#assistantChanges {{
    background: transparent;
    border: none;
    border-left: 1px solid {t["hairline_solid"]};
    padding-left: {SPACING_SM};
}}

QFrame#assistantChanges QFrame#changeCard {{
    background: transparent;
    border: none;
}}

/* 改动卡片：参数名、原值与新值 */
QFrame#changeCard {{
    background: transparent;
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QLabel#changeCardTitle {{
    font-weight: 600;
}}

QLabel#changeCardSection {{
    color: {t["text_caption"]};
    font-size: {FONT_SIZE_CAPTION};
}}

QLabel#changeCardName {{
    color: {t["text_secondary"]};
}}

QLabel#changeCardBefore {{
    color: {t["text_caption"]};
}}

QLabel#changeCardAfter {{
    color: {t["accent"]};
    font-weight: 600;
}}

/* 编辑栈：固定在工具面板下方，它自己上下各有一条细线 */
QWidget#editStack QFrame#collapsibleCard {{
    border-bottom: none;
}}
"""
