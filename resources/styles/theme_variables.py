"""OpenPictureStudio 主题变量：字体、圆角、间距、尺寸、画布绘制颜色和各主题的取值。

全局样式表的规则按界面区域放在 resources/styles/qss/，由 get_theme_qss 拼接。
"""

from __future__ import annotations

from resources.styles.semantic_colors import CANVAS_BACKGROUNDS, SEMANTIC_BEIGE, SEMANTIC_DARK, SEMANTIC_LIGHT

# =============================================================================
# 字体
# =============================================================================
FONT_FAMILIES = ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei")
FONT_FAMILY = ", ".join(f"'{family}'" for family in FONT_FAMILIES) + ", sans-serif"
FONT_FAMILY_MONO = "'SF Mono', 'Cascadia Code', 'Consolas', 'Courier New', monospace"
# 字号四档：说明、正文、标题、页标题；字重只用 400 与 600
FONT_SIZE_CAPTION = "12px"
FONT_SIZE_BODY = "14px"
FONT_SIZE_TITLE = "16px"
FONT_SIZE_PAGE_TITLE = "20px"

# =============================================================================
# 圆角与间距
# =============================================================================
# 小控件、控件、面板与对话框；胶囊取默认控件高度的一半（超过半高时 Qt 不绘制圆角）
RADIUS_SMALL = "6px"
RADIUS_CONTROL = "8px"
RADIUS_PANEL = "12px"
RADIUS_PILL = "16px"

SPACING_XS = "4px"
SPACING_SM = "8px"
SPACING_MD = "12px"
SPACING_LG = "16px"
SPACING_XL = "24px"

# =============================================================================
# 尺寸
# =============================================================================
# 控件总高（逻辑像素）：默认、紧凑（标签与小按钮）、工具条图标按钮
CONTROL_HEIGHT = 32
CONTROL_HEIGHT_COMPACT = 28
TOOL_BUTTON_SIZE = 34
TOP_BAR_HEIGHT = 48
# 底部工具条：总高，以及它与画布下沿的间距；两者之和是画布在适应窗口时让出的高度
CANVAS_TOOLBAR_HEIGHT = 42
CANVAS_TOOLBAR_MARGIN = 14
# 胶片条的默认总高
FILMSTRIP_HEIGHT = 78
FILMSTRIP_HEIGHT_COMPACT = 64
FILMSTRIP_HEIGHT_WIDE = 96
# 右侧照片信息栏的宽度；编辑工作区左侧工具栏的宽度
INFO_SIDEBAR_WIDTH = 280
INFO_SIDEBAR_WIDTH_WIDE = 308
EDIT_SIDEBAR_WIDTH = 308
EDIT_SIDEBAR_WIDTH_WIDE = 336
# 右侧栏可拖动的范围
SIDEBAR_MIN_WIDTH = 280
SIDEBAR_MAX_WIDTH = 420
# 窗口宽度的两个分界：不足前者时右侧栏以浮层展开，达到后者时栏宽与缩略图放大一档
NARROW_WINDOW_WIDTH = 1280
WIDE_WINDOW_WIDTH = 2560
ASSISTANT_INPUT_HEIGHT = 44
ASSISTANT_INPUT_MAX_HEIGHT = 152
ASSISTANT_REFERENCE_EDGE = 48
ASSISTANT_VARIANT_HEIGHT = 280
ASSISTANT_VARIANT_SUMMARY_HEIGHT = 72
PROGRESS_RING_DIAMETER = 14
PROGRESS_RING_STROKE = 2
ASSISTANT_COMMAND_WIDTH = 300
ASSISTANT_CONTEXT_EDIT_HEIGHT = 112
ASSISTANT_MODEL_LIST_HEIGHT = 176
ASSISTANT_SETTINGS_FIELD_WIDTH = 200
ASSISTANT_NAVIGATION_WIDTH = 216
ASSISTANT_CONTEXT_WIDTH = 296
ASSISTANT_READING_WIDTH = 720
ASSISTANT_NAVIGATION_BREAKPOINT = 700
ASSISTANT_CONTEXT_BREAKPOINT = 1080
TOOL_RAIL_WIDTH = 72
PREVIEW_CARD_HEIGHT = 76
# 样式表的 min-height 作用于内容区：总高减去 1px 边框，输入框再减去上下各 4px 内边距
CONTROL_INNER = f"{CONTROL_HEIGHT - 2}px"
COMPACT_INNER = f"{CONTROL_HEIGHT_COMPACT - 2}px"
COMPACT_PILL = f"{CONTROL_HEIGHT_COMPACT // 2}px"
INPUT_INNER = f"{CONTROL_HEIGHT - 2 - 8}px"
SCROLLBAR_SIZE = "6px"
SCROLLBAR_MIN_LEN = "28px"
COMBO_DROPDOWN_WIDTH = "28px"

def px(value: str) -> int:
    """把 "12px" 这样的档位常量转为整数像素，供布局与自绘使用。"""
    return int(value.removesuffix("px"))


# =============================================================================
# 对话框窗口尺寸预设（统一管理各对话框的默认尺寸）
# =============================================================================
DIALOG_SIZES = {
    "settings": {"min_w": 760, "min_h": 520, "default_w": 960, "default_h": 640},
    "storage": {"min_w": 480, "min_h": 220, "default_w": 680, "default_h": 520},
}

# =============================================================================
# 画布渲染颜色（RGB / RGBA 元组，供 QPainter 使用）
# =============================================================================
# 与 QSS token 不同，这些颜色不走样式表，而是直接传给 QPainter / QColor，
# 用于裁切框、网格线、套索路径、ID 照片引导线等"画在图像上的覆盖物"。
#
# 设计：保持两套独立色板，按当前主题（dark / light）自动切换。
# - CANVAS_COLORS_DARK：原始深色画布配色（基准）
# - CANVAS_COLORS_LIGHT：仅覆盖必要的差异项，其余继承 DARK
# - CANVAS_COLORS：主题感知代理对象，下标访问自动按当前主题取色，
#   现有 callsite 写法 ``CANVAS_COLORS["bg_base"]`` 无需修改即可跟随主题切换。

CANVAS_COLORS_DARK: dict = {
    "bg_base": (21, 26, 32),
    "bg_lighter": (42, 42, 42),
    "bg_grid": (45, 45, 45),
    "overlay_dim": (0, 0, 0, 140),
    "selection_border": (0, 120, 212),
    "selection_ruler": (255, 255, 255, 80),
    "handle_border": (255, 255, 255),
    "handle_fill": (0, 120, 212),
    "handle_drag_fill": (255, 80, 80),
    "handle_node_add": (30, 220, 150),
    "handle_node_subtract": (255, 200, 120),
    "region_fill_add": (0, 120, 212, 58),
    "region_fill_subtract": (255, 150, 40, 52),
    "region_stroke_add": (0, 190, 255),
    "region_stroke_subtract": (255, 170, 75),
    "region_draft_fill": (0, 120, 212),
    "region_draft_stroke_add": (0, 220, 255),
    "region_draft_stroke_subtract": (255, 190, 120),
    "region_close_hint_stroke": (255, 240, 120),
    "region_close_hint_fill": (255, 240, 120, 96),
    "grid_line_default": (0, 220, 130),
    "grid_line_selected": (255, 165, 0),
    "grid_line_hover": (255, 255, 255, 200),
    "grid_cell_fill_a": (0, 120, 212, 35),
    "grid_cell_fill_b": (255, 200, 50, 35),
    "grid_cell_text": (255, 255, 255, 180),
    "preview_checker_a": (255, 255, 255),
    "preview_checker_b": (205, 205, 205),
    "placeholder_thumb": (60, 60, 60),
    "error_thumb": (80, 30, 30),
    "shape_dim_overlay": (0, 0, 0, 140),
    "shape_selection_border": (0, 140, 255),
    "shape_hover_border": (255, 255, 255, 180),
    "shape_region_border": (255, 255, 255, 90),
    "shape_label_bg": (0, 120, 212, 220),
    "shape_label_text": (255, 255, 255),
    "shape_handle_fill": (0, 120, 212),
    "shape_handle_drag_fill": (255, 80, 80),
}

# Light 画布只列出与 dark 不同的键；其余直接复用 dark 值（彩色 accent
# 在浅色背景上同样可读，无需改动）。
_LIGHT_CANVAS_OVERRIDES: dict = {
    # 纯背景色：dark→light 翻转
    "bg_base": (243, 245, 248),
    "bg_lighter": (250, 251, 253),
    "bg_grid": (238, 240, 244),
    "placeholder_thumb": (220, 222, 226),
    "error_thumb": (240, 200, 200),
    # 原本依赖"白色"在深色画布上呈现的元素：翻成深色
    "selection_ruler": (40, 40, 40, 100),
    "handle_border": (60, 60, 60),
    "grid_line_hover": (60, 60, 60, 200),
    "grid_cell_text": (40, 40, 40, 200),
    "shape_hover_border": (60, 60, 60, 200),
    "shape_region_border": (60, 60, 60, 110),
    # 亮色 accent 在浅色画布上对比度不足：略压暗
    "grid_line_default": (0, 180, 100),
    "grid_line_selected": (220, 130, 0),
}

CANVAS_COLORS_LIGHT: dict = {**CANVAS_COLORS_DARK, **_LIGHT_CANVAS_OVERRIDES}

# Beige 画布颜色 - 温暖的米黄色调
_BEIGE_CANVAS_OVERRIDES: dict = {
    # 纯背景色：温暖的米黄色
    "bg_base": (245, 240, 232),
    "bg_lighter": (250, 247, 242),
    "bg_grid": (240, 235, 225),
    "placeholder_thumb": (225, 218, 205),
    "error_thumb": (240, 200, 200),
    # 深色元素在米黄色背景上
    "selection_ruler": (60, 50, 40, 100),
    "handle_border": (80, 70, 55),
    "grid_line_hover": (80, 70, 55, 200),
    "grid_cell_text": (60, 50, 40, 200),
    "shape_hover_border": (80, 70, 55, 200),
    "shape_region_border": (80, 70, 55, 110),
    # 金色 accent 在米黄色画布上
    "grid_line_default": (180, 150, 80),
    "grid_line_selected": (200, 160, 60),
}

CANVAS_COLORS_BEIGE: dict = {**CANVAS_COLORS_DARK, **_BEIGE_CANVAS_OVERRIDES}


class _CanvasColorsView:
    """主题感知的画布配色代理对象。

    所有 dict 风格访问 (``[key]`` / ``.get()`` / ``in`` / 迭代等) 会在
    调用时刻动态查询当前主题，返回对应的 dark / light / beige 值。

    判定规则：
    - ``QApplication.property("ops.theme")`` 以 ``"light"`` 开头 → CANVAS_COLORS_LIGHT
    - ``QApplication.property("ops.theme")`` 以 ``"beige"`` 开头 → CANVAS_COLORS_BEIGE
    - 其他情况 → CANVAS_COLORS_DARK
    """

    __slots__ = ()

    @staticmethod
    def _current() -> dict:
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                name = app.property("ops.theme")
                if isinstance(name, str):
                    if name.startswith("light"):
                        return CANVAS_COLORS_LIGHT
                    elif name.startswith("beige"):
                        return CANVAS_COLORS_BEIGE
        except Exception:
            pass
        return CANVAS_COLORS_DARK

    def __getitem__(self, key):
        return self._current()[key]

    def get(self, key, default=None):
        return self._current().get(key, default)

    def __contains__(self, key):
        return key in self._current()

    def __iter__(self):
        return iter(self._current())

    def __len__(self):
        return len(self._current())

    def keys(self):
        return self._current().keys()

    def items(self):
        return self._current().items()

    def values(self):
        return self._current().values()

    def __repr__(self):
        return f"<CANVAS_COLORS theme-aware proxy: {len(self)} keys>"


# 向后兼容：保留 CANVAS_COLORS 作为入口名，但底层切成代理对象
# 现有 ``CANVAS_COLORS["bg_base"]`` 写法继续工作并自动跟随主题
CANVAS_COLORS = _CanvasColorsView()


# 校验 dark / light 画布键集合一致，防止漏键运行时 KeyError
assert frozenset(CANVAS_COLORS_DARK.keys()) == frozenset(CANVAS_COLORS_LIGHT.keys()), (
    "CANVAS_COLORS_DARK / LIGHT key mismatch: "
    f"only in DARK={sorted(set(CANVAS_COLORS_DARK) - set(CANVAS_COLORS_LIGHT))}, "
    f"only in LIGHT={sorted(set(CANVAS_COLORS_LIGHT) - set(CANVAS_COLORS_DARK))}"
)

# =============================================================================
# 主题取值：语义键见 semantic_colors.py
# =============================================================================
DARK = dict(SEMANTIC_DARK)
LIGHT = dict(SEMANTIC_LIGHT)
BEIGE = dict(SEMANTIC_BEIGE)


def _build_qss(theme: dict) -> str:
    """根据主题变量字典生成完整 QSS 字符串。

    各界面区域的规则在 resources/styles/qss/，按这里的顺序拼接。同级规则后写的生效，调整顺序会改变外观。
    """
    # 规则模块引用本文件的字体与尺寸常量，放在函数里导入以免循环导入
    from resources.styles.qss import assistant, base, buttons, controls, inputs, workspace

    return "".join(section.rules(theme) for section in (base, buttons, inputs, workspace, controls, assistant))


# =============================================================================
# Token 契约 (Token Contract)
# =============================================================================
# 所有内置主题必须拥有完全一致的 key 集合，否则切主题时某些控件取不到色值会 KeyError。
# 在此显式校验，任何漏键立刻在 import 时报错，而不是运行时才暴露。
assert frozenset(DARK.keys()) == frozenset(LIGHT.keys()) == frozenset(BEIGE.keys()), (
    "Theme key mismatch: "
    f"only in DARK={sorted(set(DARK) - set(LIGHT) - set(BEIGE))}, "
    f"only in LIGHT={sorted(set(LIGHT) - set(DARK) - set(BEIGE))}, "
    f"only in BEIGE={sorted(set(BEIGE) - set(DARK) - set(LIGHT))}"
)

# 所有主题都必须提供的 token 集合 —— 以 DARK 为权威基准
REQUIRED_TOKENS: frozenset[str] = frozenset(DARK.keys())


# =============================================================================
# 主题表：主题名 → token 字典
# =============================================================================
THEMES: dict[str, dict] = {
    "dark": DARK,
    "light": LIGHT,
    "beige": BEIGE,
}


def get_theme_tokens_by_name(theme_name: str) -> dict:
    """按主题名获取 token 字典，未知主题回退到 DARK。"""
    return THEMES.get(theme_name, DARK)


def get_theme_qss(theme_name: str, extra: str = "", *, canvas_background: str = "theme") -> str:
    """按主题名生成完整 QSS，可选追加额外片段；canvas_background 为固定画布底色的名称。"""
    tokens = get_theme_tokens_by_name(theme_name)
    if canvas_background in CANVAS_BACKGROUNDS:
        tokens = {**tokens, "canvas": CANVAS_BACKGROUNDS[canvas_background]}
    qss = _build_qss(tokens)
    if extra.strip():
        return qss + "\n" + extra
    return qss
