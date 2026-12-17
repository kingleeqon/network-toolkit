# -*- coding: utf-8 -*-
"""图表统一视觉规范：仪表盘风（用户从三张样张里选的 C 方案）。

CRC 趋势 / Ping 检测 / 导出 PNG 共用一份，Rust 版同口径：

- 浅灰底（#f1f5f9）+ 白色绘图区卡片，边框浅灰，网格浅灰细线；
- 排行图前三名红/橙/黄突出，其余蓝色，数值标注深色、Top3 加粗；
- 标题左对齐大号加粗 + 灰色副标题（日期·范围·关键结论），
  GUI 卡片小图只用卡片头标题、副标题省略，导出 PNG 用完整版；
- 走势图柱蓝 + 累计线橙；多线用鲜明分类色（蓝/橙/绿/紫/红…）；
- 深色主题是深色版仪表盘：深灰底 + 稍亮绘图区，不白底刺眼。

本模块不 import matplotlib（只在函数里鸭子类型调用），
工具层和 UI 层都能安全引用，Python 3.8 兼容。
"""

# 鲜明分类色板：多线/多目标循环用（蓝/橙/绿/紫/红打头）
SERIES = ["#2563eb", "#f97316", "#16a34a", "#9333ea", "#dc2626",
          "#0891b2", "#db2777", "#d97706", "#4f46e5", "#65a30d"]
# 深色底上同色板略提亮，保证对比度
SERIES_DARK = ["#60a5fa", "#fb923c", "#4ade80", "#c084fc", "#f87171",
               "#22d3ee", "#f472b6", "#fbbf24", "#818cf8", "#a3e635"]

PRIMARY = "#3b82f6"      # 排行其余名次 / 走势柱的蓝
TOP = ["#dc2626", "#f97316", "#f59e0b"]   # 前三名红/橙/黄
ALERT = "#dc2626"        # 严重丢包/无回包红
RESET = "#f97316"        # 计数器重置橙（与第 2 名同色，靠斜纹+文字区分）
ZERO = "#cbd5e1"         # 零值灰
OK = "#16a34a"           # 正常绿（只用于小面积）
CUM = "#f97316"          # 走势图区间累计增量线橙

_LIGHT = {
    "bg": "#f1f5f9", "card": "#ffffff", "text": "#0f172a",
    "muted": "#64748b", "grid": "#e2e8f0", "axis": "#e2e8f0",
    "series": SERIES, "primary": PRIMARY, "top": TOP, "alert": ALERT,
    "reset": RESET, "zero": ZERO, "ok": OK, "cum": CUM,
}
_DARK = {
    "bg": "#0f172a", "card": "#1e293b", "text": "#f1f5f9",
    "muted": "#94a3b8", "grid": "#334155", "axis": "#334155",
    "series": SERIES_DARK, "primary": "#60a5fa",
    "top": ["#ef4444", "#fb923c", "#fbbf24"], "alert": "#ef4444",
    "reset": "#fb923c", "zero": "#475569", "ok": "#4ade80",
    "cum": "#fb923c",
}

# 字号规范（卡片会按宽度整体缩放，这里是基准值）
FS_TITLE = 14        # 导出图主标题（左对齐加粗）
FS_SUBTITLE = 10      # 导出图灰色副标题
FS_LABEL = 8.5       # 轴标题
FS_TICK = 8          # 刻度
FS_LEGEND = 8
FS_NOTE = 8          # 柱端/线端数值标注（仪表盘风标注要看得清）
LINE_WIDTH = 2.0
MARKER_SIZE = 3.6
BAR_HEIGHT = 0.58    # 横向柱高（样张比例，间距透气）
BAR_WIDTH = 0.38     # 纵向柱宽上限（实际宽度按数量自适应，见 bar_width）


def bar_width(count, fig_width=None):
    """纵向柱宽（占一个类目槽位的比例）：柱子太粗看着突兀（用户反馈）。

    按柱子数量自适应：数量少更窄（0.32）、数量多可稍宽（上限 0.38）。
    宽图（Ping 丢包图 7.2 英寸）里目标少时槽位本身很宽，再按物理
    宽度封顶（约 0.36 英寸），不让单根柱子撑满画面；下限 0.12
    保证再窄也看得见。fig_width 传 Figure 宽度（英寸），不传只按数量。
    """
    n = max(1, int(count or 1))
    if n <= 3:
        width = 0.32
    elif n <= 6:
        width = 0.34
    elif n <= 10:
        width = 0.36
    else:
        width = BAR_WIDTH
    if fig_width:
        # 绘图区约占图宽 82%，槽位物理宽 = 绘图区宽 / n
        cap = 0.36 * n / (float(fig_width) * 0.82)
        width = min(width, max(cap, 0.12))
    return width

# GUI 当前主题（进程内全局）：工具在同进程线程里建图，读这个决定深浅。
# CLI/bridge 子进程不设，默认浅色仪表盘底，导出 PNG 干净。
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


def rank_colors(values, dark=None):
    """排行柱着色：正增长前三名红/橙/黄，其余蓝；重置橙、零灰。

    values 顺序不限（排行图是下→上显示序），按数值大小定名次；
    并列时先出现的靠前。返回与 values 等长的颜色列表。
    """
    p = palette(dark)
    order = sorted((i for i, v in enumerate(values) if v > 0),
                   key=lambda i: -values[i])
    rank = dict((i, r) for r, i in enumerate(order))
    colors = []
    for i, v in enumerate(values):
        if v < 0:
            colors.append(p["reset"])
        elif v == 0:
            colors.append(p["zero"])
        elif rank.get(i, 99) < 3:
            colors.append(p["top"][rank[i]])
        else:
            colors.append(p["primary"])
    return colors, rank


def style_figure(fig, dark=None):
    """图底色：浅灰仪表盘底（深色主题深灰底）。"""
    p = palette(dark)
    try:
        fig.patch.set_facecolor(p["bg"])
    except Exception:
        pass
    return p


def style_axes(ax, dark=None, grid_axis="y"):
    """统一坐标轴：白色绘图区卡片、浅灰边框、单向浅灰网格、统一字号。

    grid_axis: "x"/"y"/None。排行图传 "x"，走势/折线传 "y"。
    返回色板 dict，调用方取语义色用。
    """
    p = palette(dark)
    try:
        ax.set_facecolor(p["card"])
        for spine in ax.spines.values():
            spine.set_visible(True)
            spine.set_color(p["axis"])
            spine.set_linewidth(0.9)
        ax.tick_params(colors=p["muted"], labelsize=FS_TICK,
                       length=0, pad=4)
        for label in (ax.xaxis.label, ax.yaxis.label):
            label.set_color(p["muted"])
            label.set_fontsize(FS_LABEL)
        if ax.title is not None:
            ax.title.set_color(p["text"])
            ax.title.set_fontsize(FS_TITLE)
            ax.title.set_fontweight("bold")
        # 先关掉已有网格再按规范重开，避免双层网格叠出脏线
        ax.grid(False)
        if grid_axis:
            ax.grid(True, axis=grid_axis, color=p["grid"],
                    linewidth=0.8, alpha=1.0)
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


def set_heading(fig, title, subtitle=""):
    """给图挂导出用标题/副标题（GUI 卡片小图不画，导出 PNG 才画）。"""
    try:
        fig._ntk_heading = (str(title or ""), str(subtitle or ""))
    except Exception:
        pass
    return fig


def draw_export_heading(fig, title=None, subtitle=None, dark=None):
    """导出前画左对齐大号加粗标题 + 灰色副标题，返回要移除的 artist 列表。

    title/subtitle 不传则用 set_heading 挂的；都没有就不画。
    标题画在绘图区上方（figure 坐标），bbox_inches="tight" 会把
    它收进图片；GUI 内嵌渲染不走这里，卡片头已有标题不重复。
    """
    heading = getattr(fig, "_ntk_heading", None) or ("", "")
    if title is None:
        title = heading[0]
    if subtitle is None:
        subtitle = heading[1]
    if not title and not subtitle:
        return []
    p = palette(dark)
    artists = []
    try:
        # 左边缘与绘图区对齐：取第一个 axes 的左界（constrained_layout
        # 已算好时位置可信；取不到就退回 figure 左边距）
        x = 0.02
        try:
            fig.canvas.draw()   # 先让 constrained_layout 定版再取左界
        except Exception:
            pass
        if fig.axes:
            x = fig.axes[0].get_position().x0
        if title:
            artists.append(fig.text(
                x, 1.045, title, ha="left", va="bottom",
                fontsize=FS_TITLE, fontweight="bold", color=p["text"]))
        if subtitle:
            artists.append(fig.text(
                x, 1.01 if title else 1.045, subtitle, ha="left",
                va="bottom", fontsize=FS_SUBTITLE, color=p["muted"]))
    except Exception:
        pass
    return artists


# 旧灰色标注集合：切主题重涂时只动这些中性色文字，系列色标注不动
_NEUTRAL_TEXT = {"#555555", "#666666", "#6b7a8d", "#93a5bc",
                 "#7f8c8d", "#888888", "#2f3a47", "#e6edf7",
                 "#0f172a", "#64748b", "#f1f5f9", "#94a3b8"}


def restyle_figure(fig, dark):
    """主题切换时把已有 Figure 重涂成新主题（底色/卡片/轴/刻度/图例）。

    系列线/柱的颜色在深浅底上都可读，不动，避免把语义色洗掉；
    中性色文字（数值标注/标题）跟随主题，深色标注不会留在深底上。
    """
    p = palette(dark)
    try:
        fig.patch.set_facecolor(p["bg"])
    except Exception:
        pass
    for ax in getattr(fig, "axes", []) or []:
        try:
            ax.set_facecolor(p["card"])
            for spine in ax.spines.values():
                if spine.get_visible():
                    spine.set_color(p["axis"])
            ax.tick_params(colors=p["muted"])
            for label in ax.get_xticklabels() + ax.get_yticklabels():
                # 排行标签是深色正文色，刻度是灰色：按原色归类跟随
                if str(label.get_color()).lower() in ("#0f172a", "#f1f5f9"):
                    label.set_color(p["text"])
                else:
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
                        text.set_color(p["text"])
                except Exception:
                    continue
        except Exception:
            continue
    return p
