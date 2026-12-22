"""按钮：普通、确认、品牌、危险与浅色按钮，分体按钮、文字与图标按钮、开关与标签、下拉、展开按钮、预览卡片和工具按钮。"""

from __future__ import annotations

from resources.styles.semantic_colors import BRAND_PRESSED_SHADE, brand_gradient_states, mix, translucent
from resources.styles.theme_variables import (COMBO_DROPDOWN_WIDTH, COMPACT_INNER, COMPACT_PILL, CONTROL_HEIGHT,
                                              CONTROL_INNER, FONT_SIZE_CAPTION, PREVIEW_CARD_HEIGHT, RADIUS_CONTROL,
                                              RADIUS_PANEL, RADIUS_SMALL, SPACING_MD, SPACING_SM, SPACING_XS,
                                              TOOL_BUTTON_SIZE)


def _gradient(colors: tuple[str, str, str]) -> str:
    """品牌渐变的样式表写法：自左向右略向下倾，中间色位于 58%。"""
    first, middle, last = colors
    return f"qlineargradient(x1:0, y1:0, x2:1, y2:0.25, stop:0 {first}, stop:0.58 {middle}, stop:1 {last})"


def rules(t: dict) -> str:
    brand = {state: _gradient(stops) for state, stops in brand_gradient_states(t["surface"]).items()}
    # 画布上的按钮底色：文字颜色的浅层。画布底色可另选，用不透明的控件色会和画布混在一起
    on_canvas = {state: translucent(t["text_primary"], alpha) for state, alpha in (("hover", 0.10), ("pressed", 0.16))}
    return f"""
/* 按钮 */
QPushButton,
QPushButton#appleButton {{
    background-color: {mix(t["surface"], t["control"], 0.88)};
    color: {t["text_primary"]};
    border: 1px solid transparent;
    border-radius: {RADIUS_CONTROL};
    padding: 0 {SPACING_MD};
    min-height: {CONTROL_INNER};
    font-weight: 400;
}}

QPushButton:hover,
QPushButton#appleButton:hover {{
    background-color: {mix(t["control"], t["control_border"], 0.24)};
}}

QPushButton:pressed,
QPushButton#appleButton:pressed {{
    background-color: {mix(t["control"], t["control_border"], 0.44)};
}}

QPushButton[focusVisible="true"]:focus,
QPushButton#appleButton[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton:disabled,
QPushButton#appleButton:disabled {{
    background-color: {t["control_disabled"]};
    color: {t["text_disabled"]};
    border-color: transparent;
}}

/* 确认按钮（强调色） */
QPushButton#applePrimaryButton {{
    background-color: {t["accent"]};
    color: {t["on_accent"]};
    border-color: {t["accent"]};
    font-weight: 600;
}}

QPushButton#applePrimaryButton:hover {{
    background-color: {t["accent_hover"]};
    border-color: {t["accent_hover"]};
}}

QPushButton#applePrimaryButton:pressed {{
    background-color: {t["accent_pressed"]};
    border-color: {t["accent_pressed"]};
}}

QPushButton#applePrimaryButton[focusVisible="true"]:focus {{
    border-color: {t["text_primary"]};
}}

QPushButton#applePrimaryButton:disabled {{
    background-color: {t["accent_disabled"]};
    color: {t["on_accent_disabled"]};
    border-color: {t["accent_disabled"]};
}}

/* 主操作按钮（品牌渐变）：每个窗口只用于唯一的主操作 */
QPushButton#appleBrandButton {{
    background: {brand["rest"]};
    background-origin: border;
    background-clip: border;
    color: {t["on_brand"]};
    border-color: transparent;
    font-weight: 600;
}}

QPushButton#appleBrandButton:hover {{
    background: {brand["hover"]};
}}

QPushButton#appleBrandButton:pressed {{
    background: {brand["pressed"]};
}}

QPushButton#appleBrandButton[focusVisible="true"]:focus {{
    border-color: {t["text_primary"]};
}}

QPushButton#appleBrandButton:disabled {{
    background: {brand["disabled"]};
    color: {t["on_filled_disabled"]};
    border-color: transparent;
}}

/* 危险按钮 */
QPushButton#appleDestructiveButton {{
    background-color: {t["danger"]};
    color: {t["on_danger"]};
    border-color: {t["danger"]};
    font-weight: 600;
}}

QPushButton#appleDestructiveButton:hover,
QPushButton#appleDestructiveButton:pressed {{
    background-color: {t["danger_hover"]};
    border-color: {t["danger_hover"]};
}}

QPushButton#appleDestructiveButton[focusVisible="true"]:focus {{
    border-color: {t["text_primary"]};
}}

QPushButton#appleDestructiveButton:disabled {{
    background-color: {t["danger_disabled"]};
    color: {t["on_filled_disabled"]};
    border-color: {t["danger_disabled"]};
}}

QPushButton#appleTintedButton {{
    background-color: {t["accent_soft"]};
    color: {t["accent"]};
    border-color: transparent;
    font-weight: 600;
}}

QPushButton#appleTintedButton:hover {{
    border-color: {t["accent"]};
}}

QPushButton#appleTintedButton:pressed {{
    background-color: {translucent(t["accent"], 0.24)};
}}

QPushButton#appleTintedButton[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#appleTintedButton:disabled {{
    color: {t["text_disabled"]};
    background-color: {t["control_disabled"]};
    border-color: transparent;
}}

QFrame#appleSplitButton {{
    background: {brand["rest"]};
    border: none;
    border-radius: {RADIUS_CONTROL};
}}

QPushButton#appleSplitAction,
QPushButton#appleSplitMenu {{
    background: transparent;
    color: {t["on_brand"]};
    border-color: transparent;
    border-radius: 0px;
    font-weight: 600;
}}

QPushButton#appleSplitAction {{
    border-top-left-radius: {RADIUS_CONTROL};
    border-bottom-left-radius: {RADIUS_CONTROL};
}}

QPushButton#appleSplitMenu {{
    padding: 0px;
    border-left-color: {translucent(t["on_brand"], 0.35)};
    border-top-right-radius: {RADIUS_CONTROL};
    border-bottom-right-radius: {RADIUS_CONTROL};
}}

QPushButton#appleSplitAction:hover,
QPushButton#appleSplitMenu:hover {{
    background-color: {translucent(t["on_brand"], 0.12)};
}}

QPushButton#appleSplitAction:pressed,
QPushButton#appleSplitMenu:pressed {{
    background-color: {BRAND_PRESSED_SHADE};
}}

QPushButton#appleSplitAction[focusVisible="true"]:focus,
QPushButton#appleSplitMenu[focusVisible="true"]:focus {{
    border-color: {t["on_brand"]};
}}

QFrame#appleSplitButton[muted="true"] {{
    background: {brand["disabled"]};
}}

QPushButton#appleSplitAction:disabled,
QPushButton#appleSplitMenu[muted="true"] {{
    color: {t["on_filled_disabled"]};
}}

QPushButton#appleSplitAction:disabled {{
    border-color: transparent;
}}

QPushButton#appleSplitMenu:disabled {{
    color: {t["on_filled_disabled"]};
    background-color: {translucent(t["surface"], 0.65)};
    border-color: transparent;
}}

/* 文字和图标 */
QPushButton#appleGhostButton,
QPushButton#appleIconButton {{
    background-color: transparent;
    color: {t["text_secondary"]};
    border-color: transparent;
}}

QPushButton#appleGhostButton:hover,
QPushButton#appleIconButton:hover {{
    background-color: {t["control"]};
    color: {t["text_primary"]};
}}

QPushButton#appleGhostButton:pressed,
QPushButton#appleIconButton:pressed {{
    background-color: {t["well"]};
    color: {t["text_primary"]};
}}

QPushButton#appleGhostButton:checked,
QPushButton#appleIconButton:checked {{
    background-color: {t["accent_soft"]};
    color: {t["accent"]};
}}

QPushButton#appleGhostButton[focusVisible="true"]:focus,
QPushButton#appleIconButton[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#appleGhostButton:disabled,
QPushButton#appleIconButton:disabled {{
    background-color: transparent;
    color: {t["text_disabled"]};
    border-color: transparent;
}}

QPushButton#appleBrandButton[compact="true"],
QPushButton#appleDestructiveButton[compact="true"],
QPushButton#appleTintedButton[compact="true"],
QPushButton#appleGhostButton[compact="true"],
QPushButton#appleButton[compact="true"],
QPushButton#applePrimaryButton[compact="true"] {{
    border-radius: {RADIUS_SMALL};
    padding: 0 {SPACING_SM};
    min-height: {COMPACT_INNER};
    font-size: {FONT_SIZE_CAPTION};
}}

QPushButton#appleIconButton {{
    border-radius: {RADIUS_SMALL};
    padding: 0px;
    min-height: 0px;
    min-width: 0px;
}}

QPushButton#appleIconButton[circular="true"] {{
    min-width: {TOOL_BUTTON_SIZE - 2}px;
    min-height: {TOOL_BUTTON_SIZE - 2}px;
    border-radius: {TOOL_BUTTON_SIZE // 2 - 1}px;
}}

QPushButton#appleIconButton[circular="true"][compact="true"] {{
    min-width: {COMPACT_INNER};
    min-height: {COMPACT_INNER};
    border-radius: {COMPACT_PILL};
}}

QPushButton#appleIconButton[filled="true"] {{
    background-color: {t["accent"]};
    border-color: transparent;
}}

QPushButton#appleIconButton[filled="true"]:hover {{
    background-color: {t["accent_hover"]};
}}

QPushButton#appleIconButton[filled="true"]:pressed {{
    background-color: {t["accent_pressed"]};
}}

QPushButton#appleIconButton[filled="true"][focusVisible="true"]:focus {{
    border-color: {t["text_primary"]};
}}

QPushButton#appleIconButton[filled="true"]:disabled {{
    background-color: {t["accent_disabled"]};
    border-color: transparent;
}}

/* 画布上的空状态用文字按钮，悬停与按下的底色取文字颜色的浅层，任何画布底色上都看得出 */
QPushButton#appleGhostButton[onCanvas="true"]:enabled:hover {{
    background-color: {on_canvas["hover"]};
}}

QPushButton#appleGhostButton[onCanvas="true"]:enabled:pressed {{
    background-color: {on_canvas["pressed"]};
}}

/* 开关按钮与标签 */
QPushButton#toggleButton,
QPushButton#chip {{
    background-color: {mix(t["surface"], t["control"], 0.88)};
    color: {t["text_primary"]};
    border: 1px solid transparent;
    font-weight: 400;
}}

QPushButton#toggleButton {{
    border-radius: {RADIUS_CONTROL};
    padding: 0 {SPACING_MD};
    min-height: {CONTROL_INNER};
}}

QPushButton#chip {{
    border-radius: {RADIUS_CONTROL};
    padding: 0 {SPACING_MD};
    min-height: {COMPACT_INNER};
}}

QPushButton#chip[flat="true"] {{
    padding: 0 {SPACING_SM};
    font-size: {FONT_SIZE_CAPTION};
}}

QPushButton#toggleButton[flat="true"],
QPushButton#chip[flat="true"] {{
    background-color: transparent;
    color: {t["text_secondary"]};
}}

QPushButton#toggleButton:hover,
QPushButton#chip:hover {{
    background-color: {mix(t["control"], t["control_border"], 0.24)};
    color: {t["text_primary"]};
}}

QPushButton#toggleButton:pressed,
QPushButton#chip:pressed {{
    background-color: {mix(t["control"], t["control_border"], 0.44)};
    color: {t["text_primary"]};
}}

QPushButton#toggleButton:checked,
QPushButton#chip:checked {{
    background-color: {t["accent_soft"]};
    color: {t["accent"]};
    font-weight: 600;
}}

QPushButton#toggleButton[focusVisible="true"]:focus,
QPushButton#chip[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#toggleButton:disabled,
QPushButton#chip:disabled {{
    background-color: {t["control_disabled"]};
    color: {t["text_disabled"]};
}}

QPushButton#toggleButton[flat="true"]:disabled,
QPushButton#chip[flat="true"]:disabled {{
    background-color: transparent;
}}

QPushButton#appleDropDown {{
    background-color: {t["page"]};
    color: {t["text_primary"]};
    border: 1px solid {t["control_border"]};
    border-radius: {RADIUS_CONTROL};
    padding: 0 28px 0 {SPACING_MD};
    text-align: left;
    font-weight: 400;
    min-height: {CONTROL_INNER};
}}

QPushButton#appleDropDown:hover,
QPushButton#appleDropDown:pressed {{
    background-color: {t["page"]};
    border-color: {t["text_caption"]};
}}

QPushButton#appleDropDown[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#appleDropDown:disabled {{
    background-color: {t["surface"]};
    color: {t["text_disabled"]};
    border-color: {t["hairline_solid"]};
}}

/* 无框的下拉：只显示文字与箭头符号，用于筛选这类行内选择 */
QPushButton#appleDropDown[flat="true"] {{
    background-color: transparent;
    border-color: transparent;
    border-radius: {RADIUS_SMALL};
    padding: 0 28px 0 {SPACING_SM};
    font-weight: 600;
    min-height: {COMPACT_INNER};
}}

QPushButton#appleDropDown[flat="true"]:hover,
QPushButton#appleDropDown[flat="true"]:pressed {{
    background-color: {t["control"]};
    border-color: transparent;
}}

QPushButton#appleDropDown[flat="true"][focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#appleDropDown[flat="true"]:disabled {{
    background-color: transparent;
    border-color: transparent;
}}

QPushButton#appleDropDown[compact="true"] {{
    min-height: {COMPACT_INNER};
    padding: 0 {COMBO_DROPDOWN_WIDTH} 0 {SPACING_SM};
    font-size: {FONT_SIZE_CAPTION};
    border-radius: {RADIUS_SMALL};
}}

QPushButton#appleDropDown[flat="true"][compact="true"] {{
    color: {t["text_secondary"]};
    font-weight: 400;
    padding-left: {SPACING_XS};
}}

QPushButton#appleDropDown[flat="true"][compact="true"]:disabled {{
    color: {t["text_disabled"]};
}}

QPushButton#appleDropDown[open="true"] {{
    border-color: {t["accent"]};
}}

QPushButton#appleDropDown[flat="true"][open="true"] {{
    background-color: {t["control"]};
    border-color: transparent;
}}

QPushButton#disclosureButton {{
    background-color: transparent;
    color: {t["text_primary"]};
    border: 1px solid transparent;
    border-radius: {RADIUS_SMALL};
    text-align: left;
    padding: 0px;
    min-height: 0px;
    font-weight: 600;
}}

QPushButton#disclosureButton[tall="true"] {{
    min-height: {CONTROL_HEIGHT + 2}px;
}}

QPushButton#disclosureButton:hover {{
    background-color: {t["control"]};
}}

QPushButton#disclosureButton:pressed {{
    background-color: {t["well"]};
}}

QPushButton#disclosureButton:disabled {{
    color: {t["text_disabled"]};
    background-color: transparent;
}}

QPushButton#disclosureButton[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#previewCard {{
    min-height: {PREVIEW_CARD_HEIGHT - 2}px;
    max-height: {PREVIEW_CARD_HEIGHT - 2}px;
    padding: 0px;
    background-color: {t["surface"]};
    border: 1px solid {t["hairline_solid"]};
    border-radius: {RADIUS_PANEL};
}}

QPushButton#previewCard:hover,
QPushButton#previewCard:pressed {{
    border-color: {t["control_border"]};
}}

QPushButton#previewCard:checked {{
    background-color: transparent;
    border-color: transparent;
}}

QPushButton#previewCard[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QPushButton#previewCard:disabled {{
    border-color: {t["hairline_solid"]};
    background-color: {t["control_disabled"]};
}}

QPushButton::menu-indicator {{
    image: none;
    width: 0px;
}}

QToolButton {{
    color: {t["text_secondary"]};
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS_CONTROL};
    padding: 0 {SPACING_SM};
    min-height: {CONTROL_INNER};
    font-weight: 400;
}}

QToolButton:hover {{
    background-color: {t["control"]};
    border-color: transparent;
    color: {t["text_primary"]};
}}

QToolButton:pressed {{
    background-color: {t["well"]};
    border-color: transparent;
    color: {t["text_primary"]};
}}

QToolButton:checked {{
    background-color: {t["accent_soft"]};
    border-color: transparent;
    color: {t["accent"]};
}}

QToolButton[focusVisible="true"]:focus {{
    border-color: {t["accent"]};
}}

QToolButton:disabled {{
    color: {t["text_disabled"]};
    background-color: transparent;
}}

QToolButton::menu-indicator {{
    image: none;
    width: 0px;
}}

QToolButton#navigationButton {{
    font-size: {FONT_SIZE_CAPTION};
    padding: {SPACING_XS} 0;
}}

QToolButton#navigationButton:checked {{
    font-weight: 600;
}}
"""
