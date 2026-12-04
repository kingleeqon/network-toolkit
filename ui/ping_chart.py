# -*- coding: utf-8 -*-
"""批量 Ping 的实时图表（FR-205 §6.2）。

两张/三张图，**复用同一个 Figure 原地重画**：
- 延迟走势：X=包序号，Y=RTT(ms)，多目标不同颜色同图对比
- 丢包率：各目标丢包率柱状对比，丢包高的在前
- 详情：单个目标的 RTT 明细 + 统计标注（多目标时挑最差的那个）

实时刷新的做法是 `new_figure()` 建一次，之后每帧调 `draw_xxx()` 在**同一个
Figure** 上重画，由 ChartView 原地 `draw_idle()`。不要每帧新建 Figure——
那样必须销毁并重建 Tk canvas，整块卡片重排重绘，肉眼看到的就是"一直闪"。

线程约束：本模块只产出/修改 Figure 对象，**不创建任何 Tk 控件**；
`draw_xxx()` 由主线程调用（数据由工作线程以纯数据形式投递），避免跨线程改图。

降采样：单目标最多 _MAX_POINTS 点，防止 3600s/100ms 产生 36000 点拖垮渲染。
"""
# matplotlib 中文字体（按可用性降级）
_CN_FONTS = ["Microsoft YaHei", "SimHei", "SimSun", "KaiTi", "DengXian"]
_MAX_POINTS = 500
# 多目标时最多画几条线/几根柱（图例和颜色循环都撑不住更多）
MAX_LEGEND = 8
# 无回包目标（100% 丢包）在延迟图里的标记色
_NO_REPLY_COLOR = "#e05c5c"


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
    for name in _CN_FONTS:
        try:
            matplotlib.rcParams["font.sans-serif"] = [name]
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
    fig = Figure(figsize=(width, height), dpi=100)
    fig.add_subplot(111)
    return fig


def _axes(fig):
    return fig.axes[0] if fig.axes else fig.add_subplot(111)


def draw_latency(fig, raw):
    """把延迟数据画进 fig。

    raw: [(label, [(seq, rtt), ...]), ...] 或
         {"series": [...], "no_reply": [label, ...]}

    **无回包的目标（100% 丢包）也要占一个位置**：图例里给出条目，
    并在坐标区底部画一条红虚线标出「这些目标一个包都没回来」。
    否则用户填了 3 个 IP、图上只有 2 条线时，会以为图漏了一个目标。
    """
    _setup_font()
    series, no_reply = _split_latency(raw)
    ax = _axes(fig)
    ax.clear()          # 同一 Axes 对象只清内容，对象本身不换 → hover/尺寸都不受影响
    has_data = False
    truncated = False
    for label, pts in series:
        if len(pts or []) > _MAX_POINTS:
            truncated = True
        pts = _downsample(pts)
        if not pts:
            continue
        has_data = True
        ax.plot([p[0] for p in pts], [p[1] for p in pts],
                marker="o", markersize=2, linewidth=1.2, label=label)
    # 无回包的目标：只进图例，不画曲线（本来就没有点可画）
    for label in no_reply:
        ax.plot([], [], color=_NO_REPLY_COLOR, linestyle="--",
                label="%s（无回包）" % label)
    if no_reply:
        # 底部一条红线：告诉用户"这几个目标全程没有回包"
        try:
            from matplotlib.transforms import blended_transform_factory
            ax.autoscale_view()
            y0 = ax.get_ylim()[0]
            trans = blended_transform_factory(ax.transAxes, ax.transData)
            ax.plot([0.0, 1.0], [y0, y0], transform=trans,
                    color=_NO_REPLY_COLOR, linewidth=1.2,
                    linestyle="--", alpha=0.55)
        except Exception:
            pass
        has_data = True
    ax.set_xlabel("包序号")
    ax.set_ylabel("RTT (ms)")
    title = "延迟走势%s" % ("（已降采样）" if truncated else "")
    if no_reply:
        # 图内也写一句：卡片标题在图外，用户盯着图看时更容易注意到少了曲线
        # （文案要短，卡片很窄，长句会被截断）
        title += "（%d 个无回包）" % len(no_reply)
    ax.set_title(title, fontsize=10)
    ax.grid(True, alpha=0.3)
    if has_data:
        # 多目标时只给前 8 个上图例，避免小卡片里图例盖住曲线
        # （matplotlib 3.11 的 legend 没有 max_items，只能自己切，且两边必须等长）
        handles, labels = ax.get_legend_handles_labels()
        if len(labels) > MAX_LEGEND:
            handles = handles[:MAX_LEGEND] + [handles[0]]
            labels = labels[:MAX_LEGEND] + ["…"]
        ax.legend(handles, labels, loc="upper right", fontsize=8)
    fig.tight_layout()
    return fig


def draw_loss(fig, loss_by_target):
    """把丢包率画进 fig。loss_by_target: [(label, loss_pct), ...]"""
    _setup_font()
    ax = _axes(fig)
    ax.clear()
    items = sorted([(str(label), float(loss)) for label, loss in (loss_by_target or [])],
                   key=lambda kv: -kv[1])
    if items:
        ax.bar(range(len(items)), [v for _, v in items], color="#d9534f", alpha=0.85)
        ax.set_xticks(range(len(items)))
        ax.set_xticklabels([k for k, _ in items], rotation=30, ha="right", fontsize=8)
    ax.set_ylabel("丢包率 (%)")
    ax.set_ylim(0, 100)
    ax.set_title("丢包率对比")
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    return fig


def draw_detail(fig, result):
    """把单个目标的明细画进 fig（result 为 PingResult）。"""
    _setup_font()
    ax = _axes(fig)
    ax.clear()
    pts = _downsample(getattr(result, "series", []))
    if pts:
        ax.plot([p[0] for p in pts], [p[1] for p in pts], "o-",
                color="#0e8ba8", markersize=3, linewidth=1.2)
    text = ("目标 %s | 发包 %d / 收包 %d | 丢包 %.1f%% | 抖动 %.1fms | 平均 %.1fms"
            % (getattr(getattr(result, "target", None), "ip", "-"),
               getattr(result, "sent", 0), getattr(result, "received", 0),
               getattr(result, "loss_pct", 0.0), getattr(result, "jitter", 0.0) or 0.0,
               getattr(result, "rtt_avg", 0.0) or 0.0))
    ax.set_title(text, fontsize=9)
    ax.set_xlabel("包序号")
    ax.set_ylabel("RTT (ms)")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    return fig
