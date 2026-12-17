# -*- coding: utf-8 -*-
"""批量 Ping 的实时图表（FR-205 §6.2）。

两张/三张图，复用同一个 Figure 原地重画：
- 延迟走势：X=包序号，Y=RTT(ms)，多目标不同颜色同图对比
- 丢包率：各目标丢包率柱状对比，丢包高的在前
- 详情：单个目标的 RTT 明细 + 统计标注（多目标时挑最差的那个）

实时刷新的做法是 `new_figure()` 建一次，之后每帧调 `draw_xxx()` 在同一个
Figure 上重画，由 ChartView 原地 `draw_idle()`。不要每帧新建 Figure，
那样必须销毁并重建 Tk canvas，整块卡片重排重绘，肉眼看到的就是"一直闪"。

线程约束：本模块只产出/修改 Figure 对象，不创建任何 Tk 控件；
`draw_xxx()` 由主线程调用（数据由工作线程以纯数据形式投递），避免跨线程改图。

降采样：单目标最多 _MAX_POINTS 点，防止 3600s/100ms 产生 36000 点拖垮渲染。
"""
# matplotlib 中文字体（按可用性降级）
_CN_FONTS = ["Microsoft YaHei", "SimHei", "SimSun", "KaiTi", "DengXian",
             "Noto Sans CJK SC", "Noto Serif CJK SC", "WenQuanYi Micro Hei"]
_MAX_POINTS = 500
# 多目标时最多画几条线/几根柱（图例和颜色循环都撑不住更多）
MAX_LEGEND = 6            # 图例最多 6 条 + 省略号（多了会撑出图表底部）
from core import chart_style as cs

# 无回包目标（100% 丢包）在延迟图里的标记色（仪表盘红）
_NO_REPLY_COLOR = cs.ALERT


def _tight_layout_safe(fig):
    """只在首次布局时跑 tight_layout。

    ChartView._apply_scale 会按标签 bbox 算出精确边距并给 Figure 上锁；
    之后每次 render 若还跑 tight_layout，就会把算好的边距重置成错误值
    （中文竖排的「丢包率 (%)」会被切掉）。尺寸变化时由 ChartView 解锁。
    """
    if getattr(fig, "_ntk_margin_lock", False):
        return
    try:
        fig.tight_layout(pad=1.6)
    except Exception:
        pass


def _clamp_points(pts):
    """序号与 RTT 都是非负量：负值/NaN 是解析异常，画图前钳到 0 并丢 NaN。"""
    out = []
    for pt in pts or []:
        try:
            x, y = float(pt[0]), float(pt[1])
        except (TypeError, ValueError, IndexError):
            continue
        if y != y or x != x:
            continue
        out.append((max(0.0, x), max(0.0, y)))
    return out


def _nonneg_ylim(ax, values):
    """延迟/丢包等非负量的 y 轴下限钉 0。

    自动定界在小延迟（回环 0.5ms）时会把下限拖到 -0.1 一带，
    刻度出现负数，用户会以为测出了负延迟。全 0/单点/空数据
    也给固定 0~1，不退化。
    """
    vals = [max(0.0, float(v)) for v in values if v == v]
    hi = max(vals) if vals else 0.0
    ax.set_ylim(0, hi * 1.15 if hi > 0 else 1.0)
    try:
        from matplotlib.ticker import MaxNLocator
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
    except Exception:
        pass


def _integer_xaxis(ax, xmax=0):
    """包序号必须是整数刻度：matplotlib 默认会挑 0/2.5/5/7.5 这种间隔，
    看起来像"0.5 个包"，用户看到会以为数据错了。"""
    try:
        from matplotlib.ticker import MaxNLocator, FormatStrFormatter
        ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=10))
        ax.xaxis.set_major_formatter(FormatStrFormatter("%d"))
        # MaxNLocator 会把范围往左扩一格（出现 -3 这种刻度），包序号从 0 起；
        # 单点/空数据右界至少 1，轴范围不退化
        ax.set_xlim(0, max(1.0, float(xmax or 0)))
    except Exception:
        pass


def _split_latency(raw):
    """把延迟数据拆成 (曲线列表, 无回包目标列表)。

    raw 有两种形态：
      · 旧格式：[(label, [(seq, rtt), ...]), ...]
      · 新格式：{"series": [...], "no_reply": [label, ...]}
    """
    if isinstance(raw, dict):
        return list(raw.get("series") or []), list(raw.get("no_reply") or [])
    return list(raw or []), []


def _setup_font():
    import matplotlib
    from matplotlib import font_manager
    available = set(f.name for f in font_manager.fontManager.ttflist)
    for name in _CN_FONTS:
        if name in available:
            matplotlib.rcParams["font.sans-serif"] = [name]
            break
    else:
        for f in font_manager.findSystemFonts():
            low = f.lower()
            if "cjk" in low or "wqy" in low or "hei" in low:
                try:
                    font_manager.fontManager.addfont(f)
                    matplotlib.rcParams["font.sans-serif"] = [
                        font_manager.FontProperties(fname=f).get_name()]
                    break
                except Exception:
                    continue
    try:
        matplotlib.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


def _downsample(series):
    """等距降采样到 ≤_MAX_POINTS 点，保留首末。"""
    pts = list(series or [])
    if len(pts) <= _MAX_POINTS:
        return pts
    step = len(pts) / float(_MAX_POINTS)
    out = []
    i = 0.0
    while i < len(pts) and len(out) < _MAX_POINTS - 1:
        out.append(pts[int(i)])
        i += step
    if out and out[-1] != pts[-1]:
        out.append(pts[-1])
    return out


def new_figure(width=7.2, height=3.2):
    """建一个只有单个坐标轴的空 Figure（实时图只建一次，之后原地重画）。"""
    _setup_font()
    from matplotlib.figure import Figure
    fig = Figure(figsize=(width, height), dpi=100,
                 facecolor=cs.palette()["bg"])
    fig.add_subplot(111)
    return fig


def _axes(fig):
    return fig.axes[0] if fig.axes else fig.add_subplot(111)


def draw_latency(fig, raw):
    """把延迟数据画进 fig。

    raw: [(label, [(seq, rtt), ...]), ...] 或
         {"series": [...], "no_reply": [label, ...]}

    无回包的目标（100% 丢包）也要占一个位置：图例里给出条目，
    并在坐标区底部画一条红虚线标出「这些目标一个包都没回来」。
    否则用户填了 3 个 IP、图上只有 2 条线时，会以为图漏了一个目标。
    """
    _setup_font()
    series, no_reply = _split_latency(raw)
    ax = _axes(fig)
    ax.clear()          # 同一 Axes 对象只清内容，对象本身不换 → hover/尺寸都不受影响
    pal = cs.palette()
    cs.style_figure(fig)
    has_data = False
    truncated = False
    all_x, all_y = [], []
    for idx, (label, pts) in enumerate(series):
        if len(pts or []) > _MAX_POINTS:
            truncated = True
        pts = _clamp_points(_downsample(pts))
        if not pts:
            continue
        has_data = True
        all_x += [p[0] for p in pts]
        all_y += [p[1] for p in pts]
        ax.plot([p[0] for p in pts], [p[1] for p in pts],
                marker="o", markersize=cs.MARKER_SIZE,
                linewidth=cs.LINE_WIDTH,
                color=pal["series"][idx % len(pal["series"])],
                label=label)
    # 无回包的目标：只进图例，不画曲线（本来就没有点可画）
    for label in no_reply:
        ax.plot([], [], color=_NO_REPLY_COLOR, linestyle="--",
                label="%s（无回包）" % label)
    if no_reply:
        # 底部一条红线：告诉用户"这几个目标全程没有回包"
        try:
            from matplotlib.transforms import blended_transform_factory
            y0 = 0.0  # 无回包红线贴 0 轴，不贴自动定界的负下限
            trans = blended_transform_factory(ax.transAxes, ax.transData)
            ax.plot([0.0, 1.0], [y0, y0], transform=trans,
                    color=pal["alert"], linewidth=1.2,
                    linestyle="--", alpha=0.7)
        except Exception:
            pass
        has_data = True
    # 不再设图内标题：卡片标题就在图外，图内再写一遍是重复；
    # 降采样/无回包这类状态信息并进轴名和图例，不占标题行
    ax.set_xlabel("包序号%s" % ("（已降采样）" if truncated else ""))
    ax.set_ylabel("RTT (ms)", labelpad=8)
    _nonneg_ylim(ax, all_y)
    _integer_xaxis(ax, max(all_x) if all_x else 0)
    cs.style_axes(ax, grid_axis="y")
    if has_data:
        # 多目标时图例封顶 6 条：卡片只有 200~520px 高，9~10 行图例
        # 就算字号不放大也会撑出底部（用户看到"右边往下穿"）。
        # 完整目标列表在结果表里，图上只标前几个代表色。
        handles, labels = ax.get_legend_handles_labels()
        if len(labels) > MAX_LEGEND:
            handles = handles[:MAX_LEGEND] + [handles[0]]
            labels = labels[:MAX_LEGEND] + ["…"]
        # 矮画布下纵向堆叠 5 行就会穿出图表底部，改成上方横排 3 列，
        # 无论窗口多矮都只占一两行
        legend = ax.legend(handles, labels, loc="upper center",
                           bbox_to_anchor=(0.5, 1.04), ncol=3,
                           frameon=False, handlelength=1.6,
                           handletextpad=0.4, borderpad=0.2,
                           labelspacing=0.25, columnspacing=1.0)
        cs.style_legend(legend)
    # 导出 PNG 用完整标题+副标题；GUI 卡片小图不画（卡片头已有标题）
    n_targets = len(series) + len(no_reply)
    sub = "%d 个目标" % n_targets
    if all_y:
        sub += " · 最高延迟 %.1fms" % max(all_y)
    if no_reply:
        sub += " · %d 个目标无回包" % len(no_reply)
    cs.set_heading(fig, "Ping 延迟走势", sub)
    _tight_layout_safe(fig)
    return fig


def draw_loss(fig, loss_by_target):
    """把丢包率画进 fig。loss_by_target: [(label, loss_pct), ...]"""
    _setup_font()
    ax = _axes(fig)
    ax.clear()
    # 丢包率钳到 0~100：负丢包/超 100 都是统计异常，不画到轴外
    items = sorted([(str(label), min(100.0, max(0.0, float(loss))))
                    for label, loss in (loss_by_target or [])],
                   key=lambda kv: -kv[1])
    pal = cs.palette()
    cs.style_figure(fig)
    if items:
        # 仪表盘风按严重度着色：0 丢包灰（柱高为 0 只留标注）、
        # 轻微橙、严重红，数值深色加粗
        colors = [pal["zero"] if v == 0 else
                  (pal["reset"] if v < 20 else pal["alert"])
                  for _, v in items]
        # 柱宽按目标数自适应并按物理宽度封顶：目标少时不撑满宽图
        ax.bar(range(len(items)), [v for _, v in items], color=colors,
               width=cs.bar_width(len(items), fig.get_figwidth()))
        for i, (_, v) in enumerate(items):
            ax.text(i, v + 2.5, "%g%%" % v, ha="center", va="bottom",
                    fontsize=cs.FS_NOTE, fontweight="bold",
                    color=pal["text"])
        ax.set_xticks(range(len(items)))
        ax.set_xticklabels([k for k, _ in items], rotation=20,
                           ha="right", fontsize=cs.FS_TICK)
        ax.set_xlim(-0.5, len(items) - 0.5)
    else:
        ax.set_xlim(0, 1)
    ax.set_ylabel("丢包率 (%)", labelpad=8)
    ax.set_ylim(0, 100)
    cs.style_axes(ax, grid_axis="y")
    if items:
        worst_label, worst_v = items[0]
        cs.set_heading(fig, "丢包率对比",
                       "%d 个目标 · 最高 %s %g%%"
                       % (len(items), worst_label, worst_v))
    _tight_layout_safe(fig)
    return fig


def draw_detail(fig, result):
    """把单个目标的明细画进 fig（result 为 PingResult）。"""
    _setup_font()
    ax = _axes(fig)
    ax.clear()
    pal = cs.palette()
    cs.style_figure(fig)
    pts = _clamp_points(_downsample(getattr(result, "series", [])))
    if pts:
        ax.plot([p[0] for p in pts], [p[1] for p in pts], "o-",
                color=pal["primary"], markersize=cs.MARKER_SIZE,
                linewidth=cs.LINE_WIDTH)
    text = ("目标 %s | 发包 %d / 收包 %d | 丢包 %.1f%% | 抖动 %.1fms | 平均 %.1fms"
            % (getattr(getattr(result, "target", None), "ip", "-"),
               max(0, getattr(result, "sent", 0) or 0),
               max(0, getattr(result, "received", 0) or 0),
               min(100.0, max(0.0, getattr(result, "loss_pct", 0.0) or 0.0)),
               max(0.0, getattr(result, "jitter", 0.0) or 0.0),
               max(0.0, getattr(result, "rtt_avg", 0.0) or 0.0)))
    ax.set_title(text, fontsize=9, color=pal["text"], loc="left",
                 fontweight="bold")
    cs.set_heading(fig, "Ping 目标详情", text)
    ax.set_xlabel("包序号")
    ax.set_ylabel("RTT (ms)", labelpad=8)
    _nonneg_ylim(ax, [p[1] for p in pts])
    _integer_xaxis(ax, max([p[0] for p in pts]) if pts else 0)
    cs.style_axes(ax, grid_axis="y")
    ax.title.set_fontsize(9)   # 统计行较长，比规范标题小一号防溢出
    _tight_layout_safe(fig)
    return fig
