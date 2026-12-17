# -*- coding: utf-8 -*-
"""图表统一视觉规范：CRC 趋势 / Ping 检测 / 导出 PNG 共用一份。

以前每张图各写各的颜色和字号，画出来就是 matplotlib 默认长相：
纯红大柱子、图例带框、网格满屏、字号大小不一。这里收敛成一套
克制的现代样式（参考 Tableau 分类色板 + AntV 的轴/网格处理）：

- 主色沉稳蓝，告警橙红降饱和，重置橙，零值灰；
- 去上/右边框，轴线浅灰，网格只留一个方向的细虚线低透明；
- 刻度/轴标题/标注字号统一，图例无边框横排；
- 深浅两套：GUI 切深色主题时图表底色/文字跟随（set_dark_mode），
  CLI 导出默认浅色白底。

本模块不 import matplotlib（只在函数里鸭子类型调用），
工具层和 UI 层都能安全引用，Python 3.8 兼容。
"""

# 分类色板（Tableau 10 降饱和版）：多线/多目标循环用
SERIES = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f",
          "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac"]
# 深色底上同色板略提亮，保证对比度
SERIES_DARK = ["#7aa6c9", "#f5a65b", "#e88a8b", "#93c9c4", "#82bb7a",
               "#f2d67c", "#c69bb8", "#ffb3bc", "#bfa08d", "#cfccc8"]

# 语义色：排行/增长柱不再用纯红，用沉稳蓝灰打底、告警才橙红。
# CRC 排行本身就是"谁涨得多"，整列同色即可，颜色只区分状态：
# 正增长=主蓝（第一名可由数值标注区分），重置=橙，零=灰。
PRIMARY = "#4e79a7"
ALERT = "#d96a5f"        # 降饱和橙红：丢包/无回包
RESET = "#e08a3c"        # 计数器重置橙
ZERO = "#b6bec9"         # 零值灰
OK = "#6aa877"           # 正常绿（降饱和，只用于小面积）

_LIGHT = {
    "bg": "#ffffff", "text": "#2f3a47", "muted": "#6b7a8d",
    "grid": "#e3e9f0", "axis": "#c3cedb", "series": SERIES,
    "primary": PRIMARY, "alert": ALERT, "reset": RESET,
    "zero": ZERO, "ok": OK,
}
_DARK = {
    "bg": "#142138", "text": "#e6edf7", "muted": "#93a5bc",
    "grid": "#26395a", "axis": "#3a5278", "series": SERIES_DARK,
    "primary": "#7aa6c9", "alert": "#e88a8b", "reset": "#f0a35e",
    "zero": "#5c6f88", "ok": "#82bb7a",
}

# 字号规范（卡片会按宽度整体缩放，这里是基准值）
FS_TITLE = 10.5
FS_LABEL = 8.5       # 轴标题
FS_TICK = 8          # 刻度
FS_LEGEND = 8
FS_NOTE = 7.5        # 柱端/线端数值标注
LINE_WIDTH = 1.8
MARKER_SIZE = 3.2
BAR_HEIGHT = 0.62    # 横向柱高（间距更透气）
BAR_WIDTH = 0.52     # 纵向柱宽

# GUI 当前主题（进程内全局）：工具在同进程线程里建图，读这个决定深浅。
# CLI/bridge 子进程不设，默认浅色白底，导出 PNG 干净。
_DARK_MODE = False


def set_dark_mode(dark):
    """GUI 切主题时调用；之后新建的图跟随，已有图由 chart_view 重涂。"""
    global _DARK_MODE
    _DARK_MODE = bool(dark)


def dark_mode():
    return _DARK_MODE


def palette(dark=None):
    if dark is None:
        dark = _DARK_MODE
    return dict(_DARK if dark else _LIGHT)


def style_figure(fig, dark=None):
    """图底色跟随主题。"""
    p = palette(dark)
    try:
        fig.patch.set_facecolor(p["bg"])
    except Exception:
        pass
    return p


def style_axes(ax, dark=None, grid_axis="y"):
    """统一坐标轴：去上/右边框、浅灰轴线、单向细虚线网格、统一字号。

    grid_axis: "x"/"y"/None。排行图传 "x"，走势/折线传 "y"。
    返回色板 dict，调用方取语义色用。
    """
    p = palette(dark)
    try:
        ax.set_facecolor(p["bg"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(p["axis"])
            ax.spines[side].set_linewidth(0.8)
        ax.tick_params(colors=p["muted"], labelsize=FS_TICK,
                       length=0, pad=4)
        for label in (ax.xaxis.label, ax.yaxis.label):
            label.set_color(p["muted"])
            label.set_fontsize(FS_LABEL)
        if ax.title is not None:
            ax.title.set_color(p["text"])
            ax.title.set_fontsize(FS_TITLE)
        # 先关掉已有网格再按规范重开，避免双层网格叠出脏线
        ax.grid(False)
        if grid_axis:
            ax.grid(True, axis=grid_axis, color=p["grid"],
                    linewidth=0.7, linestyle=(0, (4, 3)), alpha=0.9)
            ax.set_axisbelow(True)
    except Exception:
        pass
    return p


def style_legend(legend, dark=None):
    """图例无边框、文字跟随主题、标记小。"""
    if legend is None:
        return
    p = palette(dark)
    try:
        legend.get_frame().set_visible(False)
        for text in legend.get_texts():
            text.set_color(p["text"])
            text.set_fontsize(FS_LEGEND)
    except Exception:
        pass


# 旧灰色标注集合：切主题重涂时只动这些中性色文字，系列色标注不动
_NEUTRAL_TEXT = {"#555555", "#666666", "#6b7a8d", "#93a5bc",
                 "#7f8c8d", "#888888", "#2f3a47", "#e6edf7"}


def restyle_figure(fig, dark):
    """主题切换时把已有 Figure 重涂成新主题（底色/轴/刻度/图例/中性文字）。

    系列线/柱的颜色在深浅底上都可读，不动，避免把语义色洗掉。
    """
    p = palette(dark)
    try:
        fig.patch.set_facecolor(p["bg"])
    except Exception:
        pass
    for ax in getattr(fig, "axes", []) or []:
        try:
            ax.set_facecolor(p["bg"])
            for side, spine in ax.spines.items():
                if spine.get_visible():
                    spine.set_color(p["axis"])
            ax.tick_params(colors=p["muted"])
            for label in ax.get_xticklabels() + ax.get_yticklabels():
                label.set_color(p["muted"])
            for label in (ax.xaxis.label, ax.yaxis.label):
                label.set_color(p["muted"])
            if ax.title is not None:
                ax.title.set_color(p["text"])
            for line in (ax.get_xgridlines() + ax.get_ygridlines()):
                line.set_color(p["grid"])
            style_legend(ax.get_legend(), dark)
            for text in ax.texts:
                try:
                    if str(text.get_color()).lower() in _NEUTRAL_TEXT:
                        text.set_color(p["muted"])
                except Exception:
                    continue
        except Exception:
            continue
    return p
