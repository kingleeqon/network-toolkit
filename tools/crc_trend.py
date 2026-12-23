# -*- coding: utf-8 -*-
"""CRC 趋势分析（基于历史 result.xlsx 按天累积，一次生成多张图）。

复用 output/crc_compare/*/result.xlsx 作为历史库，一次运行可按需同时产出：
- 全局接口 CRC 差值排行 TopN（锁定指定日期，不再跨日累加）
- 按厂商分别排行（每个厂商一张）
- 按设备排行（指定设备或差值最大的若干台）
- 接口走势图（单接口双轴明细；多接口额外出一张同轴对比图）
- 持续恶化接口排行（最近连续 N 天 CRC 都在增长的接口，链路劣化早期信号）

口径说明：所有排行图都基于「单日快照」（默认最新一天），
避免历史累积多天后把多天差值相加导致数值失真。走势图与恶化识别才使用全量历史。

图表以 matplotlib Figure 对象通过 CHART 消息投递到主线程，
由 ui/chart_view.py 内嵌渲染（网格卡片 + 放大 + 悬浮取值）。
结果表不承载图表内容，保持为空。
"""
import math
import threading
from pathlib import Path

from core import chart_style as cs
from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from infra import crc_history as ch

# matplotlib 中文字体（按可用性降级）
_CN_FONTS = ["Microsoft YaHei", "SimHei", "SimSun", "KaiTi", "DengXian",
             "Noto Sans CJK SC", "Noto Serif CJK SC", "WenQuanYi Micro Hei"]

# 每张排行图最多展示的接口数（卡片高约 410px，再多标签就会互相压）
_PER_CHART_MAX = 22
# 走势图接口名留空时，自动取该设备差值最大的前 N 个接口
_AUTO_TREND_MAX = 5


def _trim_num(s):
    """去掉 "1.0" 这种没有意义的尾零（只在小数点存在时才动）。"""
    return s[:-2] if s.endswith(".0") else s


def _cn_num(v, _pos=None):
    """坐标轴数字简写：亿/万，避免千分位长数字在窄图里挤成一团。

    不能一律取整：走势图左轴刻度 1800、2400 都会变成 "2千"，
    同一根轴上出现两个一模一样的标签，看图的根本分不清谁是谁。
    所以万位以下不缩写（"2,400" 只 5 个字符，塞得下），
    万位以上保留 1 位小数（1.2万 / 1.5万），到千万级再取整。
    """
    try:
        a = abs(v)
    except TypeError:
        return str(v)
    if a >= 100000000:
        return _trim_num("%.1f" % (v / 100000000.0)) + "亿"
    if a >= 1000000:                       # ≥100 万：整数万就够区分了（658万）
        return "%.0f万" % (v / 10000.0)
    if a >= 10000:
        return _trim_num("%.1f" % (v / 10000.0)) + "万"
    # 小数刻度（坐标范围退化时会出现 ±0.5 之类）：保留有效小数位
    if 0 < a < 1:
        return ("%.2f" % v).rstrip("0").rstrip(".")
    return format(int(round(v)), ",")


# 接口类型缩写：长前缀在 267px 宽的卡片里占掉半个标签区，
# 且截断后 "Ten-GigabitEthernet1/0/8" 和 "Ethernet1/0/8" 都会变成
# "…Ethernet1/0/8"，两种完全不同的口显示成一个名字。
# 注意顺序：必须先匹配长的（Ten-GigabitEthernet 含 GigabitEthernet 子串）。
_IFACE_ABBR = (
    ("Ten-GigabitEthernet", "XGE"),
    ("TenGigabitEthernet", "XGE"),
    ("TwentyFiveGigE", "25GE"),
    ("HundredGigE", "HGE"),
    ("FortyGigE", "FoGE"),
    ("M-GigabitEthernet", "MGE"),
    # 华为/中兴的万兆口常写成 XGigabitEthernet，不加这条会被截成 "…Ethernet1/0/1"，
    # 和真·千兆口的名字撞车
    ("XGigabitEthernet", "XGE"),
    ("GigabitEthernet", "GE"),
    ("FastEthernet", "FE"),
    ("Ethernet", "Eth"),
)


def _abbr_iface(s):
    """把常见接口长前缀换成业界通用缩写（XGE/GE/Eth…）。"""
    for full, short in _IFACE_ABBR:
        if s.startswith(full):
            return short + s[len(full):]
    return s


def _short(name, n=14):
    """标签压缩：先换缩写，仍超长才保留尾部截断。

    接口名区分度在末尾（...1/0/1 与 ...1/0/2），从右侧截断会让整列标签
    长得一模一样；而长前缀（Ten-GigabitEthernet）又占掉半个标签区。
    两步走：先缩写掉前缀，剩下的通常 14 字符内够放，不必截断。
    """
    s = _abbr_iface(str(name or ""))
    if len(s) <= n:
        return s
    return "…" + s[-(n - 1):]


def _device_tail(name, n=12):
    """设备名尾巴：长设备名区分度在末尾（…-N7718-01），取最后两段。

    排行标签只写接口名（Eth5/45）看不出是哪台设备；全名又太长。
    取尾巴两段拼接口名，如 N7718-01·Eth5/45，长度和区分度都够。
    """
    s = str(name or "").strip()
    if len(s) <= n:
        return s
    parts = [p for p in s.replace("_", "-").split("-") if p]
    tail = "-".join(parts[-2:]) if len(parts) >= 2 else s
    if len(tail) <= n:
        return tail
    return "…" + tail[-(n - 1):]


def _axis_num(v):
    """坐标轴刻度简写：整数量级写 1千/1万/10万/100万/1000万/1亿。

    与柱端数值标注 _cn_num 分工：刻度是整数量级，用「千」才整齐；
    柱端是具体值，3409 写 3,409 比 3.4千 更准。
    """
    if v == 0:
        return "0"
    sign = "-" if v < 0 else ""
    a = abs(v)
    for unit, name in ((100000000, "亿"), (10000, "万"), (1000, "千")):
        if a >= unit and a % unit == 0:
            return "%s%s%s" % (sign, _trim_num("%g" % (a / float(unit))), name)
    return sign + _cn_num(a)


def _ensure_span(ax, which="y"):
    """坐标范围退化时撑开跨度。

    数据全等或只有一个点时 autoscale 会给出 lo == hi，
    MaxNLocator 于是吐出 5 个一模一样的刻度（图上就是 0 0 0 0 0）。
    """
    try:
        lo, hi = (ax.get_ylim() if which == "y" else ax.get_xlim())
        if hi - lo > 1e-12:
            return
        pad = max(abs(hi), 1.0)
        if which == "y":
            ax.set_ylim(lo - pad, hi + pad)
        else:
            ax.set_xlim(lo - pad, hi + pad)
    except Exception:
        pass


def _tick_positions(n, want=3):
    """等距挑 want 个刻度位置（含首尾），日期标签才不会叠在一起。

    266px 宽的卡片里一个 "10-25" 就要 40px，放 5 个必然首尾相撞。
    """
    if n <= want:
        return list(range(n))
    if want <= 1:
        return [n - 1]
    idx = [int(round(i * (n - 1) / float(want - 1))) for i in range(want)]
    return sorted(set(idx))


def _insufficient_figure(Figure, days):
    """历史不足时给一张最小的提示卡，而不是画一张空图。

    要点：
    1. 不建坐标轴，单日数据下 autoscale 会退化（±0.05 的刻度配空白坐标区），
       把提示塞进坐标区还会被 `_scale_figure` 放大到撑破卡片；
    2. 每行不超过 8 个字，卡片只有 266px 宽，9pt 的中文一行放得下 10 个字左右，
       写成整句（"当前仅 1 天历史（2026-10-28）"）会左右两边同时被裁掉。
    """
    pal = cs.palette()
    fig = Figure(figsize=(2.4, 2.2), layout="constrained", facecolor=pal["bg"])
    ax = fig.add_subplot(111)
    ax.axis("off")
    if days < 2:
        head = "数据不足"
        body = "仅 %d 天历史\n需要至少 2 天\n明天再采集一次" % days
    else:
        head = "暂无数据"
        body = "可用历史 %d 天\n未找到该接口\n的采集记录" % days
    ax.text(0.5, 0.62, head, ha="center", va="center", transform=ax.transAxes,
            fontsize=11, color=pal["reset"], weight="bold")
    ax.text(0.5, 0.32, body, ha="center", va="center", transform=ax.transAxes,
            fontsize=8.5, color=pal["muted"], linespacing=1.9)
    return fig


def _setup_matplotlib():
    """配置 matplotlib（中文字体），返回 Figure 类；失败返回 None。"""
    try:
        import matplotlib
        from matplotlib.figure import Figure
        from matplotlib import font_manager, rcParams
        available = set(f.name for f in font_manager.fontManager.ttflist)
        for name in _CN_FONTS:
            if name in available:
                rcParams["font.sans-serif"] = [name]
                break
        else:
            # 字体文件在系统里但 matplotlib 缓存没收录时，按文件名找 CJK 字体注册
            for f in font_manager.findSystemFonts():
                low = f.lower()
                if "cjk" in low or "wqy" in low or "hei" in low:
                    try:
                        font_manager.fontManager.addfont(f)
                        rcParams["font.sans-serif"] = [
                            font_manager.FontProperties(fname=f).get_name()]
                        break
                    except Exception:
                        continue
        rcParams["axes.unicode_minus"] = False
        return Figure
    except Exception:
        return None


# —— 表单动态选项（主线程只读内存，绝不反序列化）——
def _project_root_static():
    return Path(__file__).resolve().parent.parent


# 记忆化：按「所选历史目录」分别缓存 df + 两个下拉的最终选项。
# 原先只缓存默认目录一份，用户换了目录下拉还是旧数据；且 _cache_key
# 还盯着已废弃的 .history_cache.pkl，缓存更新后选项永远不刷新。
_OPT_LOCK = threading.Lock()
_OPT_MEMO = {}            # history_dir -> {key, df, date_opts, device_opts, error}
_PRELOADING = set()       # 正在预热的 history_dir 集合
_ON_READY = None          # 线程安全回调（UI 里只往队列投递事件，不碰 Tk）

_EMPTY_DEVICE = {"label": "（留空：自动取差值最大的前N台）", "value": ""}
_PLACEHOLDER_DATE = [{"label": "最新（自动）", "value": ""},
                     {"label": "（历史数据加载中…）", "value": ""}]
_PLACEHOLDER_DEVICE = [dict(_EMPTY_DEVICE),
                       {"label": "（历史数据加载中…）", "value": ""}]


def _history_dir_of(arg=None):
    """options_provider 入参兼容：无参 / 目录字符串 / 表单参数 dict。"""
    if isinstance(arg, dict):
        return str(arg.get("history_dir") or "").strip()
    return str(arg or "").strip()


def _cache_key(root, history_dir=""):
    """缓存文件指纹：缓存一更新（新跑了一次对比）选项就重新预热。"""
    try:
        cache_file = ch.cache_file_for(str(root), history_dir)
        st = cache_file.stat()
        return (str(cache_file), st.st_mtime, st.st_size)
    except Exception:
        return None


def _build_date_opts(df):
    dates = ch.list_dates(df) if df is not None else []
    opts = [{"label": "最新（自动）", "value": ""}]
    for d in reversed(dates):
        opts.append({"label": d, "value": d})
    return opts


def _build_device_opts(df):
    if df is None or df.empty:
        return [dict(_EMPTY_DEVICE)]
    actual, ok = ch.resolve_date(df)
    if not ok:
        return [dict(_EMPTY_DEVICE)]
    d = df[df[ch._COL_DATE] == actual]
    if d.empty:
        return [dict(_EMPTY_DEVICE)]
    agg = (d.assign(_a=d[ch._COL_DIFF].clip(lower=0))
             .groupby(ch._COL_DEVICE)["_a"].sum()
             .sort_values(ascending=False).head(50))
    opts = [dict(_EMPTY_DEVICE)]
    for dev, val in agg.items():
        opts.append({"label": "%s  (差值 %d)" % (dev, int(val)), "value": dev})
    return opts


def start_preload(callback=None, history_dir=""):
    """后台加载所选目录的历史并预算下拉选项。

    主线程任何时候都不会同步读 xlsx：未就绪先显示占位，预热完成后
    通过 callback 通知（callback 投递到主线程队列，不碰 Tk）。
    先读缓存，缓存未命中就在后台真扫描一次——用户刚选的新目录
    还没有缓存，只读缓存的话下拉永远是空的。
    """
    history_dir = _history_dir_of(history_dir)
    global _ON_READY
    with _OPT_LOCK:
        if callback is not None:
            _ON_READY = callback
        if history_dir in _PRELOADING:
            return
        _PRELOADING.add(history_dir)

    def worker():
        root = _project_root_static()
        df = None
        error = ""
        try:
            df = ch.load_cached(str(root), history_dir)
            if df is None:
                df = ch.scan_history(str(root), history_dir=history_dir)
        except Exception as exc:
            error = str(exc)
            df = None
        date_opts = _build_date_opts(df)
        device_opts = _build_device_opts(df)
        if error:
            # 目录无效要在下拉里看得见，而不是假装「加载中」或给旧数据
            first = error.splitlines()[0][:60]
            date_opts = [{"label": "最新（自动）", "value": ""},
                         {"label": "（目录无效：%s）" % first, "value": ""}]
            device_opts = [dict(_EMPTY_DEVICE),
                           {"label": "（目录无效，请重新选择）", "value": ""}]
        with _OPT_LOCK:
            _OPT_MEMO[history_dir] = {
                "key": _cache_key(root, history_dir), "df": df,
                "date_opts": date_opts, "device_opts": device_opts,
                "error": error}
            _PRELOADING.discard(history_dir)
            cb = _ON_READY
        if cb:
            try:
                cb()
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True,
                     name="crc-history-preload").start()


def _options_ready(history_dir=""):
    """该目录选项已预热且缓存未变？未就绪则发起后台预热（不阻塞调用方）。"""
    history_dir = _history_dir_of(history_dir)
    key = _cache_key(_project_root_static(), history_dir)
    with _OPT_LOCK:
        memo = _OPT_MEMO.get(history_dir)
        # 不要求 key 非 None：无缓存时也要记住「已尝试过」，
        # 否则每调用一次 provider 就重复起预热线程
        ready = bool(memo and memo.get("key") == key
                     and memo.get("date_opts") is not None)
    if not ready:
        start_preload(history_dir=history_dir)
    return ready


def _cached_df(history_dir=""):
    """已预热的历史 DataFrame；未就绪返回 None 并触发后台预热。"""
    history_dir = _history_dir_of(history_dir)
    if not _options_ready(history_dir):
        return None
    with _OPT_LOCK:
        memo = _OPT_MEMO.get(history_dir) or {}
        return memo.get("df")


def _date_options(arg=None):
    """分析日期下拉：最新（自动）+ 所选目录历史各天（新→旧）。"""
    history_dir = _history_dir_of(arg)
    if not _options_ready(history_dir):
        return _PLACEHOLDER_DATE
    with _OPT_LOCK:
        return _OPT_MEMO[history_dir]["date_opts"]


def _device_options(arg=None):
    """设备下拉：所选目录最新一天差值最大的前 50 台。"""
    history_dir = _history_dir_of(arg)
    if not _options_ready(history_dir):
        return _PLACEHOLDER_DEVICE
    with _OPT_LOCK:
        return _OPT_MEMO[history_dir]["device_opts"]


def _rank_subtitle(date, scope, values):
    """排行图副标题：日期·范围·关键结论（算得出才写结论，不硬凑）。"""
    parts = [str(date), scope]
    pos = sorted([v for v in values if v > 0], reverse=True)
    if len(pos) >= 2 and pos[1] > 0 and pos[0] / float(pos[1]) >= 2:
        ratio = pos[0] / float(pos[1])
        parts.append("第一名是第二名的 %s 倍"
                     % (("%.0f" % ratio) if ratio >= 10
                        else _trim_num("%.1f" % ratio)))
    return " · ".join(parts)


class CrcTrendTool(BaseTool):
    id = "crc_trend"
    name = "CRC趋势分析"
    version = "1.5.0"
    category = "采集分析类"
    description = ("基于历史 CRC 对比结果，生成单日差值排行、厂商/设备排行、"
                   "多接口走势与持续恶化识别图（界面内实时显示）")

    params = [
        ParamSpec(key="history_dir", label="历史对比目录", type="dir",
                  required=False, default="", span=2,
                  placeholder="留空使用默认 output/crc_compare",
                  help="手动选择 CRC 对比历史所在目录：可选历史根目录"
                       "（含多个日期子目录）、单个日期目录、output 目录"
                       "或项目根目录；留空使用默认 output/crc_compare。"
                       "选完后分析日期/设备下拉会按该目录刷新"),
        ParamSpec(key="date", label="分析日期", type="choice", default="",
                  options_provider=_date_options,
                  help="排行图统计的是「这一天」的 CRC 增量；默认取最新一天"),
        ParamSpec(key="show_global", label="全局 TopN 排行图", type="bool", default=True,
                  help="生成一张跨设备的接口 CRC 差值排行条形图"),
        ParamSpec(key="show_worsening", label="持续恶化接口图", type="bool", default=True,
                  help="列出最近连续 N 天 CRC 都在增长的接口（链路劣化早期信号）"),
        ParamSpec(key="worsen_days", label="连续增长天数 N", type="int", default=3,
                  min=2, max=30,
                  help="连续多少天差值都 >0 才判定为持续恶化；需历史天数≥N"),
        ParamSpec(key="show_vendor", label="按厂商排行图", type="bool", default=False,
                  help="每个厂商各生成一张接口 CRC 差值排行条形图"),
        ParamSpec(key="show_device", label="按设备排行图", type="bool", default=False,
                  help="对指定设备（或差值最大的若干设备）各生成一张排行条形图"),
        ParamSpec(key="device", label="设备（按设备图/走势图）", type="choice", default="",
                  options_provider=_device_options,
                  help="留空则自动取差值最大的前 N 台设备出图；走势图需指定设备"),
        ParamSpec(key="max_devices", label="按设备图最大台数", type="int", default=5,
                  min=1, max=30,
                  help="未指定设备时，自动选取差值最大的前 N 台设备各出一张图"),
        ParamSpec(key="show_trend", label="走势图", type="bool", default=False,
                  help="对指定接口生成每日走势（差值柱+累计线）；填多个接口时"
                       "会先出一张多接口同轴对比图，再逐个出明细"),
        ParamSpec(key="iface", label="接口名称（可逗号分隔多个）", type="text", required=False,
                  help="如 cgei-0/1/1/49 或 GE1,GE2,GE3；留空则自动取该设备差值最大的前 %d 个接口"
                       % _AUTO_TREND_MAX),
        ParamSpec(key="top_n", label="TopN 数量", type="int", default=20, min=1, max=100,
                  help="每张排行图展示的接口数量（单图最多 %d 条）" % _PER_CHART_MAX),
        ParamSpec(key="log_axis", label="对数坐标(X轴)", type="bool", default=True,
                  help="CRC 差值常跨 3~4 个数量级（实测第1名 657万、第20名 3409），"
                       "线性坐标下除第一名外全被压成看不见的一条；对数坐标能同时"
                       "看清大值和小值。出现 0 或负值时会自动退回对称对数，不会报错"),
    ]

    # 结果表不承载图表内容，保持为空列（仅占位，不 emit 数据行）
    result_columns = ["说明", "状态", "失败原因"]

    # 本工具只出图，无需结果表标签页
    output_tabs = ["chart", "log", "summary"]

    def validate_params(self, params):
        history_dir = str(params.get("history_dir") or "").strip()
        if history_dir:
            try:
                ch.resolve_history(str(_project_root_static()), history_dir)
            except ValueError as exc:
                return str(exc)
        return ""

    def run(self, params, ctx, emit):
        Figure = _setup_matplotlib()
        if Figure is None:
            raise ConfigError("未安装 matplotlib，无法生成图表；请 pip install matplotlib")

        history_dir = str(params.get("history_dir") or "").strip()
        root = self._project_root(ctx)
        try:
            base, _is_default = ch.resolve_history(str(root), history_dir)
            df = ch.scan_history(str(root), history_dir=history_dir)
        except ValueError as exc:
            raise ConfigError(str(exc))
        if df is None or df.empty:
            raise ConfigError(
                "未找到历史 CRC 对比结果（目录：%s），"
                "请先运行「接口CRC对比分析」，或在「历史对比目录」"
                "手动选择已有历史所在目录" % base)

        all_dates = ch.list_dates(df)
        ctx.log("历史目录：%s" % base)
        ctx.log("已加载历史 CRC 数据：%d 行，%d 天（%s ~ %s）"
                % (len(df), len(all_dates), all_dates[0], all_dates[-1]))

        # 锁定分析日期：排行图只统计这一天
        date, ok = ch.resolve_date(df, params.get("date"))
        if not ok:
            raise ConfigError("分析日期「%s」无数据，可选：%s"
                               % (params.get("date"), "、".join(all_dates)))
        day = df[df[ch._COL_DATE] == date]
        if day.empty:
            raise ConfigError("日期 %s 无数据" % date)

        top_n = int(params.get("top_n", 20))
        limit = min(top_n, _PER_CHART_MAX)
        log_axis = bool(params.get("log_axis", True))
        device = (params.get("device") or "").strip()
        iface_raw = (params.get("iface") or "").strip()
        emitted = 0
        warnings = []   # 部分完成原因：进摘要并让状态判 PARTIAL，不静默降级

        def _cancelled():
            """阶段检查点：取消就交已出图表数收尾，不再画新图。"""
            if not ctx.cancelled():
                return False
            ctx.log("已取消，停止生成后续图表（已生成 %d 张）" % emitted,
                    level="WARN")
            emit("done", {"summary": {"total": emitted, "charts": emitted,
                                      "history_rows": len(df),
                                      "history_days": len(all_dates),
                                      "analysis_date": date,
                                      "cancelled": True},
                          "warnings": warnings + ["用户取消，图表未生成完"]})
            return True
        ctx.log("排行统计口径：%s 单日增量（%d 条记录）" % (date, len(day)))
        # 当日负差值=计数器重置：排行只排正增长，重置单独计数提示，
        # 不让负数混进排行冒充「改善」，也不静默吞掉
        reset_count = int((day[ch._COL_DIFF] < 0).sum())
        if reset_count:
            warnings.append(
                "%s 有 %d 个接口差值为负（计数器重置：清零/重启/回绕），"
                "已排除出增长排行" % (date, reset_count))
        if top_n > _PER_CHART_MAX:
            ctx.log("TopN=%d 超过单图上限，实际展示前 %d 条" % (top_n, _PER_CHART_MAX),
                    level="WARN")

        if _cancelled():
            return
        # 1) 全局 TopN 排行
        if params.get("show_global", True):
            rank = ch.daily_rank(day, date=date, top_n=limit)
            if rank is not None and not rank.empty:
                title = "%s 全局接口 CRC 差值排行 Top%d" % (date, len(rank))
                fig = self._bar_figure(
                    Figure, rank, top_n=limit, log_axis=log_axis,
                    heading=("CRC 差值排行 Top%d" % len(rank),
                             _rank_subtitle(date, "全局接口",
                                            rank[ch._COL_DIFF].tolist())))
                if fig is not None:
                    emit("chart", {"figure": fig, "title": title})
                    emitted += 1
            else:
                ctx.log("当日无接口差值数据，跳过全局排行", level="WARN")
                warnings.append("当日无接口差值数据，全局排行图未生成")

        if _cancelled():
            return
        # 2) 持续恶化接口
        if params.get("show_worsening", True):
            need = int(params.get("worsen_days", 3))
            if len(all_dates) < need:
                msg = ("历史仅 %d 天，不足 %d 天，无法判断持续恶化"
                       "（需先累积数据）" % (len(all_dates), need))
                ctx.log(msg, level="WARN")
                warnings.append(msg + "，持续恶化图未生成")
            else:
                worse = ch.worsening_ifaces(df, min_days=need, top_n=limit)
                if worse is None or worse.empty:
                    ctx.log("未发现连续 %d 天增长的接口" % need, level="WARN")
                else:
                    title = "持续恶化接口（连续≥%d天增长）Top%d" % (need, len(worse))
                    fig = self._worsen_figure(
                        Figure, worse, log_axis=log_axis,
                        heading=("持续恶化接口 Top%d" % len(worse),
                                 "连续≥%d天增长 · 累计增量最高 %s"
                                 % (need, _cn_num(int(worse["累计增量"].max())))))
                    if fig is not None:
                        emit("chart", {"figure": fig, "title": title})
                        emitted += 1

        if _cancelled():
            return
        # 3) 按厂商排行（单日）
        if params.get("show_vendor", False):
            for vendor in ch.list_vendors(day):
                if _cancelled():
                    return
                sub = day[day[ch._COL_VENDOR] == vendor]
                rank = ch.daily_rank(sub, date=date, top_n=limit)
                if rank is None or rank.empty:
                    continue
                title = "%s 厂商 %s 接口 CRC 差值排行 Top%d" % (date, vendor, len(rank))
                fig = self._bar_figure(
                    Figure, rank, top_n=limit, log_axis=log_axis,
                    heading=("CRC 差值排行 Top%d" % len(rank),
                             _rank_subtitle(date, "厂商 %s" % vendor,
                                            rank[ch._COL_DIFF].tolist())))
                if fig is not None:
                    emit("chart", {"figure": fig, "title": title})
                    emitted += 1

        if _cancelled():
            return
        # 4) 按设备排行（单日）
        if params.get("show_device", False):
            devices = self._pick_devices(day, device, int(params.get("max_devices", 5)))
            for dev in devices:
                if _cancelled():
                    return
                sub = day[day[ch._COL_DEVICE] == dev]
                rank = ch.daily_rank(sub, date=date, top_n=limit)
                if rank is None or rank.empty:
                    continue
                title = "%s 设备 %s 接口 CRC 差值排行 Top%d" % (date, dev, len(rank))
                fig = self._bar_figure(
                    Figure, rank, top_n=limit, log_axis=log_axis,
                    heading=("CRC 差值排行 Top%d" % len(rank),
                             _rank_subtitle(date, "设备 %s" % dev,
                                            rank[ch._COL_DIFF].tolist())))
                if fig is not None:
                    emit("chart", {"figure": fig, "title": title})
                    emitted += 1

        if _cancelled():
            return
        # 5) 走势图（支持多接口对比）
        if params.get("show_trend", False):
            ifaces = [x.strip() for x in iface_raw.replace("，", ",").split(",") if x.strip()]
            # 设备/接口都留空时自动兜底：勾了「走势图」却因为没填参数一张图都不出，
            # 提示又只写在「运行日志」页（用户看的是「图表」页，只会觉得功能没做）。
            if not device:
                picked = self._pick_devices(day, "", 1)
                device = picked[0] if picked else ""
                if device:
                    ctx.log("未指定「设备」，自动选取当日差值最大的设备：%s" % device)
            if device and not ifaces:
                sub = day[day[ch._COL_DEVICE] == device]
                auto = (sub.sort_values(ch._COL_DIFF, ascending=False)[ch._COL_IFACE]
                           .head(_AUTO_TREND_MAX).tolist())
                ifaces = [str(x) for x in auto]
                if ifaces:
                    ctx.log("未指定「接口名称」，自动取该设备差值最大的 %d 个接口：%s"
                            % (len(ifaces), "、".join(ifaces)))
            if not device:
                ctx.log("当日无任何设备数据，无法生成走势图", level="WARN")
                warnings.append("当日无任何设备数据，走势图未生成")
            elif not ifaces:
                ctx.log("设备「%s」当日没有接口数据，无法生成走势图" % device, level="WARN")
                warnings.append("设备「%s」当日没有接口数据，走势图未生成" % device)
            elif len(all_dates) < 2:
                # 只有 1 天：画不出走势。只给一张提示卡，不要按接口各出一张
                # （5 个接口就是 5 张一模一样的"仅 1 天"，整页都是重复提示）
                ctx.log("历史仅 %d 天（%s），走势图需要至少 2 天数据，"
                        "本次只输出一张提示卡" % (len(all_dates), all_dates[-1]),
                        level="WARN")
                warnings.append("历史仅 %d 天，走势图需要至少 2 天，"
                                "本次只有提示卡" % len(all_dates))
                emit("chart", {"figure": _insufficient_figure(Figure, len(all_dates)),
                    "title": "CRC 走势：历史数据不足（仅 %d 天）" % len(all_dates)})
                emitted += 1
            else:
                # 多接口先出一张对比图（同一时间轴叠所有接口），再逐接口出明细
                if len(ifaces) >= 2:
                    cmp_fig = self._compare_figure(Figure, df, device, ifaces)
                    if cmp_fig is not None:
                        emit("chart", {"figure": cmp_fig,
                                       "title": "%s 多接口 CRC 走势对比（%d 个）"
                                                % (device, len(ifaces))})
                        emitted += 1
                for iface in ifaces:
                    if _cancelled():
                        return
                    fig = self._trend_figure(Figure, df, device, iface)
                    if fig is None:
                        ctx.log("接口「%s」在该设备下不足 2 天数据，已跳过" % iface,
                                level="WARN")
                        warnings.append("接口「%s」不足 2 天数据，走势图已跳过"
                                        % iface)
                        continue
                    emit("chart", {"figure": fig,
                                   "title": "%s / %s 的 CRC 走势" % (device, iface)})
                    emitted += 1

        ctx.log("图表生成完成：%d 张" % emitted)
        if emitted == 0:
            raise ConfigError("未生成任何图表：请检查所选日期/设备/接口是否有足够数据")
        # 统计口径写清：本工具不 emit 结果行，引擎 stats.total 恒为 0；
        # 真实工作量是历史行数/天数/设备数/图表数，全在这里自报
        try:
            day_devices = int(day[ch._COL_DEVICE].nunique())
        except Exception:
            day_devices = 0
        emit("done", {"summary": {
                          "total": emitted,
                          "charts": emitted,
                          "history_rows": len(df),
                          "history_days": len(all_dates),
                          "analysis_date": date,
                          "day_records": len(day),
                          "reset_interfaces": reset_count,
                          "day_devices": day_devices},
                      "warnings": warnings})

    @staticmethod
    def _pick_devices(day, device, max_devices):
        """确定按设备出图的设备列表：指定则单台，否则取当日差值最大的前 N 台。"""
        if device:
            return [device]
        agg = (day.assign(_a=day[ch._COL_DIFF].clip(lower=0))
                  .groupby(ch._COL_DEVICE)["_a"].sum()
                  .sort_values(ascending=False).head(max_devices))
        return agg.index.tolist()

    @staticmethod
    def _project_root(ctx):
        """从 ctx.output_dir 反推项目根目录（output 的上一级）。"""
        p = ctx.output_dir
        while p.name != "output" and p.parent != p:
            p = p.parent
        return p.parent

    # —— 图表构建（不绑定 canvas，线程安全）——
    @staticmethod
    def _bar_figure(Figure, rank, top_n, log_axis=True, heading=None):
        """单日接口差值排行条形图。rank 需含 设备名称/接口名称/CRC差值。"""
        if rank is None or rank.empty:
            return None
        sub = rank.head(min(top_n, _PER_CHART_MAX))
        # 数值大的排上方（barh 自下而上，故反转）
        rows = [{"iface": str(r[ch._COL_IFACE]),
                 "device": str(r[ch._COL_DEVICE]),
                 "value": int(r[ch._COL_DIFF])}
                for _, r in sub.iterrows()][::-1]
        return CrcTrendTool._draw_barh(
            Figure, rows, value_label="CRC差值", log_axis=log_axis,
            hover_sub=lambda r: r["device"][:28], heading=heading)

    @staticmethod
    def _worsen_figure(Figure, worse, log_axis=True, heading=None):
        """持续恶化接口排行：条长=累计增量，悬浮显示连续天数与最近差值。"""
        if worse is None or worse.empty:
            return None
        rows = [{"iface": str(r[ch._COL_IFACE]),
                 "device": str(r[ch._COL_DEVICE]),
                 "value": int(r["累计增量"]),
                 "days": int(r["连续天数"]),
                 "last": int(r["最近差值"])}
                for _, r in worse.iterrows()][::-1]
        return CrcTrendTool._draw_barh(
            Figure, rows, value_label="累计增量", log_axis=log_axis,
            hover_sub=lambda r: "%s\n连续 %d 天 · 最近 %d"
                                % (r["device"][:26], r["days"], r["last"]),
            heading=heading)

    @staticmethod
    def _draw_barh(Figure, rows, value_label, hover_sub=None, log_axis=True,
                   heading=None):
        """通用横向条形图：rows 已按显示顺序（下→上）排好。

        坐标口径（用户实测反馈后重做）：
        - 标签永远带设备尾巴（N7718-01·Eth5/45），只写接口名分不清设备；
        - 全正且跨数量级时在 log10 空间画柱：每个数量级一个刻度
          （1千/1万/10万/100万…）全部画出来并带网格，轴左界钉在
          最小值所在数量级，右界只留数值标注的余量，不留大片空白，
          也绝不出现负刻度（旧 symlog 自动定界会把左界拖到负数区，
          刻度还被稀疏到只剩一个「10万」）；
        - 全正但跨度小或关对数时线性轴从 0 起，刻度 5 个左右；
        - 含负值（计数器重置）才用 symlog 并显示负区，负柱橙色，
          标注写清是重置，不冒充「改善」。
        """
        if not rows:
            return None
        labels = ["%s·%s" % (_device_tail(r.get("device", "")),
                             _short(r["iface"], 14)) for r in rows]
        values = [r["value"] for r in rows]
        pos = [v for v in values if v > 0]
        has_neg = any(v < 0 for v in values)
        use_log = (bool(log_axis) and not has_neg and len(pos) == len(values)
                   and len(values) > 1 and max(pos) / float(min(pos)) >= 10)

        pal = cs.palette()
        fig = Figure(figsize=(5.2, 3.1), layout="constrained",
                     facecolor=pal["bg"])
        ax = fig.add_subplot(111)
        # 仪表盘风：前三名红/橙/黄突出，其余蓝；重置橙+斜纹
        # （与第 2 名同色，靠斜纹和「（重置）」文字区分），零灰
        colors, rank_of = cs.rank_colors(values)
        from matplotlib.ticker import (FixedLocator, FuncFormatter,
                                       MaxNLocator, NullFormatter,
                                       NullLocator)
        if use_log:
            logs = [math.log10(v) for v in values]
            lo = math.floor(min(logs))
            if 10 ** lo == min(values):
                lo -= 1        # 最小值正好在刻度上时柱长为 0，左界再退一级
            hi = max(logs) + 0.55    # 只留数值标注余量，右侧不留大片空白
            if hi - lo < 2:
                lo = hi - 2
            ax.barh(range(len(labels)), [x - lo for x in logs], left=lo,
                    color=colors, height=cs.BAR_HEIGHT)
            ax.set_xlim(lo, hi)
            ticks = [k for k in range(int(math.ceil(lo)),
                                      int(math.floor(hi)) + 1)]
            ax.xaxis.set_major_locator(FixedLocator(ticks))
            ax.xaxis.set_major_formatter(
                FuncFormatter(lambda x, _p=None: _axis_num(10 ** int(round(x)))))
            minor = [k + math.log10(m) for k in ticks for m in range(2, 10)
                     if lo < k + math.log10(m) < hi]
            ax.xaxis.set_minor_locator(FixedLocator(minor))
            ax.xaxis.set_minor_formatter(NullFormatter())
            cs.style_axes(ax, grid_axis="x")
            ax.grid(axis="x", which="minor", color=pal["grid"],
                    linewidth=0.5, alpha=0.55)
            for i, (v, x) in enumerate(zip(values, logs)):
                ax.text(x + 0.04, i, _cn_num(v), va="center", ha="left",
                        fontsize=cs.FS_NOTE, color=pal["text"],
                        fontweight="bold" if rank_of.get(i, 99) < 3 else "normal",
                        clip_on=False)
        elif has_neg:
            # 负差值=计数器重置：symlog 显示负区，刻度含负数量级和 0
            ax.barh(range(len(labels)), values, color=colors, height=cs.BAR_HEIGHT)
            ax.set_xscale("symlog", linthresh=1.0)
            lo_v, hi_v = min(values), max(values)
            ax.set_xlim(lo_v * 2.5 if lo_v < 0 else -1,
                        hi_v * 2.5 if hi_v > 0 else 1)
            ticks = []
            for bound, sign in ((abs(lo_v), -1), (hi_v, 1)):
                if bound >= 10:
                    ticks += [sign * 10 ** k for k in
                              range(1, int(math.floor(math.log10(bound))) + 1)]
            ticks = sorted(set(ticks + [0]))
            ax.xaxis.set_major_locator(FixedLocator(ticks))
            ax.xaxis.set_major_formatter(
                FuncFormatter(lambda x, _p=None: _axis_num(x)))
            ax.xaxis.set_minor_locator(NullLocator())
            ax.xaxis.set_minor_formatter(NullFormatter())
            cs.style_axes(ax, grid_axis="x")
            ax.axvline(0, color=pal["axis"], lw=0.8, ls="--", alpha=0.8)
            for i, v in enumerate(values):
                note = _cn_num(v) + ("（重置）" if v < 0 else "")
                ax.text(v * 1.18 if v > 0 else (v * 1.18 if v < 0 else 1.2),
                        i, note, va="center",
                        ha="left" if v >= 0 else "right",
                        fontsize=cs.FS_NOTE, color=pal["text"],
                        fontweight="bold" if rank_of.get(i, 99) < 3 else "normal",
                        clip_on=False)
        else:
            # 线性轴从 0 起：柱长比例真实，右界只留标注余量
            ax.barh(range(len(labels)), values, color=colors, height=cs.BAR_HEIGHT)
            hi_v = max(values) if values else 0
            ax.set_xlim(0, hi_v * 1.22 if hi_v > 0 else 1)
            ax.xaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
            ax.xaxis.set_major_formatter(
                FuncFormatter(lambda x, _p=None: _axis_num(x)))
            cs.style_axes(ax, grid_axis="x")
            for i, v in enumerate(values):
                ax.text(v + hi_v * 0.015, i, _cn_num(v), va="center",
                        ha="left", fontsize=cs.FS_NOTE, color=pal["text"],
                        fontweight="bold" if rank_of.get(i, 99) < 3 else "normal",
                        clip_on=False)
        for patch, v in zip(ax.patches, values):
            if v < 0:
                patch.set_hatch("///")
                patch.set_edgecolor(pal["card"])
        ax.set_yticks(range(len(labels)))
        # 排名序号（rows 是下→上显示序，最后一行是第 1 名）
        labels = ["%d. %s" % (len(rows) - i, lab)
                  for i, lab in enumerate(labels)]
        ax.set_yticklabels(labels, fontsize=cs.FS_TICK, color=pal["text"])
        for i, tick_label in enumerate(ax.get_yticklabels()):
            if rank_of.get(i, 99) < 3:
                tick_label.set_fontweight("bold")
        ax.set_xlabel(value_label + ("（对数坐标）" if use_log else ""))
        if heading:
            cs.set_heading(fig, heading[0], heading[1])

        items = []
        for r, lab in zip(rows, labels):
            sub = hover_sub(r) if hover_sub else r.get("device", "")[:28]
            items.append({"title": r["iface"], "label": lab,
                          "sub": sub, "value": r["value"]})
        fig._ntk_hover = {"horizontal": True, "value_label": value_label,
                          "log_axis": use_log, "items": items}
        return fig

    @staticmethod
    def _trend_figure(Figure, df, device, iface):
        """单个接口的每日 CRC 走势（左轴：当日差值柱 + 右轴：区间累计增量线）。

        累计口径用「区间累计增量」：从首日差值起只累加正增长。
        以前画 CRC 绝对值（动辄两千多万），相对每日差值几乎是平线，
        末端标注还和柱值重叠，看不出趋势。重置日差值为负，不计入
        累计、线在该点断开并标注「重置」。
        """
        trend = ch.iface_trend(df, device, iface)
        if trend.empty or len(trend) < 2:
            return None
        dates = trend[ch._COL_DATE].tolist()
        diff = trend[ch._COL_DIFF].tolist()
        xs = list(range(len(dates)))
        # 区间累计增量：只累加正增长，重置（负差值）不扣减
        cum, running = [], 0
        for v in diff:
            if v > 0:
                running += v
            cum.append(running)

        pal = cs.palette()
        fig = Figure(figsize=(3.6, 3.0), layout="constrained",
                     facecolor=pal["bg"])
        ax1 = fig.add_subplot(111)
        bar_colors = [pal["primary"] if v > 0 else
                      (pal["reset"] if v < 0 else pal["zero"]) for v in diff]
        # 柱宽按天数自适应调窄（0.32~0.38），天数少不画成大色块
        bars = ax1.bar(xs, diff,
                       width=cs.bar_width(len(xs), fig.get_figwidth()),
                       color=bar_colors, label="每日差值")
        for patch, v in zip(bars, diff):
            if v < 0:      # 重置柱斜纹，与橙色累计线/第2名色区分
                patch.set_hatch("///")
                patch.set_edgecolor(pal["card"])
        ax1.set_ylabel("每日差值（个）")
        cs.style_axes(ax1, grid_axis="y")

        ax2 = ax1.twinx()
        # 累计线在重置日断开：清零当天的点画出来会误读成趋势拐点
        cum_plot = [float("nan") if v < 0 else float(c)
                    for v, c in zip(diff, cum)]
        ax2.plot(xs, cum_plot, marker="o", ms=cs.MARKER_SIZE,
                 lw=cs.LINE_WIDTH, color=pal["cum"],
                 label="区间累计增量")
        ax2.set_ylabel("区间累计增量（个）")
        cs.style_axes(ax2, grid_axis=None)
        # 双轴图右轴是信息轴：右边框保留浅灰，上边框去掉
        ax2.spines["right"].set_visible(True)
        ax2.spines["right"].set_color(pal["axis"])
        ax2.set_zorder(ax1.get_zorder() + 1)
        ax2.patch.set_visible(False)

        ticks = _tick_positions(len(dates), 4)
        ax1.set_xticks(ticks)
        ax1.set_xticklabels([dates[i][-5:] for i in ticks],
                            fontsize=cs.FS_TICK, rotation=30, ha="left")
        ax1.axhline(0, color=pal["axis"], lw=0.8, ls="--", alpha=0.8)
        from matplotlib.ticker import FuncFormatter, MaxNLocator
        # 全正数据 y 轴下限钉 0；只有真有负差值（重置）才显示负区
        d_lo, d_hi = min(diff), max(diff)
        ax1.set_ylim(0 if d_lo >= 0 else d_lo * 1.3,
                     d_hi * 1.22 if d_hi > 0 else 1)
        # 累计增量是非负量：右轴下限永远钉 0，留足标注余量
        ax2.set_ylim(0, max(cum) * 1.22 if cum and max(cum) > 0 else 1)
        for x, v in zip(xs, diff):
            if v < 0:
                ax1.annotate("重置", (x, v), textcoords="offset points",
                             xytext=(0, -11), ha="center",
                             fontsize=cs.FS_NOTE, color=pal["reset"])
        for axis in (ax1.yaxis, ax2.yaxis):
            axis.set_major_locator(MaxNLocator(nbins=4, integer=True))
            axis.set_major_formatter(FuncFormatter(_cn_num))

        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        legend = ax1.legend(h1 + h2, l1 + l2, loc="lower left",
                            bbox_to_anchor=(0.0, 1.01), ncol=2,
                            frameon=False, handlelength=1.4,
                            handletextpad=0.4, columnspacing=1.0,
                            borderaxespad=0.1)
        cs.style_legend(legend)

        # 末点标注错开：柱值标柱顶上方，累计标线端下方，不再重叠
        if xs:
            ax1.annotate(_cn_num(diff[-1]), (xs[-1], diff[-1]),
                         textcoords="offset points", xytext=(0, 5),
                         ha="center", fontsize=cs.FS_NOTE,
                         fontweight="bold", color=pal["text"])
            if diff[-1] >= 0:
                ax2.annotate(_cn_num(cum[-1]), (xs[-1], cum[-1]),
                             textcoords="offset points", xytext=(0, -14),
                             ha="center", fontsize=cs.FS_NOTE,
                             fontweight="bold", color=pal["cum"],
                             bbox=dict(boxstyle="round,pad=0.25",
                                       facecolor=pal["bg"], alpha=0.85,
                                       edgecolor="none"))
        cs.set_heading(fig, "CRC 走势",
                       "%s / %s · %s ~ %s · 区间累计增量 %s"
                       % (device, iface, dates[0], dates[-1],
                          _cn_num(cum[-1] if cum else 0)))
        fig._ntk_hover = {
            "horizontal": False,
            "value_label": "CRC差值",
            "items": [{"title": dates[i],
                       "sub": "区间累计增量 %s%s" % (
                           cum[i],
                           "（计数器重置）" if diff[i] < 0 else ""),
                       "value": diff[i]} for i in range(len(dates))],
        }
        return fig

    @staticmethod
    def _compare_figure(Figure, df, device, ifaces):
        """多接口走势对比：同一台设备多个接口的每日 CRC 差值画在一张图上。

        逐接口出一叠明细图只能一个个看，横向比对"哪个口涨得快"要来回切；
        这张图把 N 个接口叠在同一时间轴上，一眼能看出谁在恶化。
        单点提示框放不下 N 个接口的数值，所以这张图不挂悬浮数据。
        """
        dates = None
        series = []
        for ifc in ifaces:
            tr = ch.iface_trend(df, device, ifc)
            if tr.empty or len(tr) < 2:
                continue
            if dates is None:
                dates = tr[ch._COL_DATE].tolist()
            series.append((ifc, tr))
        if dates is None or len(series) < 2:
            return None          # 不足两个接口就没有"对比"可言

        from matplotlib.ticker import FuncFormatter, MaxNLocator
        pal = cs.palette()
        fig = Figure(figsize=(3.6, 3.0), layout="constrained",
                     facecolor=pal["bg"])
        ax = fig.add_subplot(111)
        xs = list(range(len(dates)))
        # 颜色+标记形状双通道区分：颜色相近时靠形状也能分辨（色觉友好）
        palette = pal["series"]
        markers = ["o", "s", "^", "D", "v", "P", "X", "*", "h", "+"]
        chart_series = []
        end_labels = []
        for idx, (ifc, tr) in enumerate(series):
            m = dict(zip(tr[ch._COL_DATE].tolist(), tr[ch._COL_DIFF].tolist()))
            # 某天该接口缺数据时留空（NaN）：折线断开，比补 0 更诚实
            ys = [m.get(d, float("nan")) for d in dates]
            color = palette[idx % len(palette)]
            ax.plot(xs, ys, marker=markers[idx % len(markers)],
                    ms=cs.MARKER_SIZE, lw=cs.LINE_WIDTH,
                    color=color, label=_short(ifc, 12))
            # 线尾标注最新值：先收集，画完统一错开（小值挤在轴底会叠字）
            last = [(x, y) for x, y in zip(xs, ys) if y == y]
            if last:
                end_labels.append((last[-1][0], last[-1][1], color))
            chart_series.append({
                "label": _short(ifc, 12),
                "points": [[x, y] for x, y in zip(xs, ys) if y == y]})
        ax.set_ylabel("每日差值（个）")
        # 全正数据下限钉 0，不出现负刻度；真有负差值（重置）才显示负区
        all_y = [y for _ifc, tr in series
                 for y in tr[ch._COL_DIFF].tolist()]
        if all_y and min(all_y) >= 0:
            ax.set_ylim(0, max(all_y) * 1.18 if max(all_y) > 0 else 1)
        elif all_y:
            # 真有负差值（重置）才显示负区，上下界都钉死不靠自动定界
            ax.set_ylim(min(all_y) * 1.25,
                        max(all_y) * 1.18 if max(all_y) > 0 else 1)
        else:
            ax.set_ylim(0, 1)
        cs.style_axes(ax, grid_axis="y")
        ax.axhline(0, color=pal["axis"], lw=0.8, ls="--", alpha=0.8)
        # 线尾标注按值排序逐个抬高，相邻太近时错开一档不叠字
        y_span = ax.get_ylim()[1] - ax.get_ylim()[0] or 1
        placed = []
        for ex, ey, color in sorted(end_labels, key=lambda t: t[1]):
            dy = 3
            while any(abs((ey + dy / 72.0 * y_span / 3.0) - py) < y_span * 0.035
                      for py in placed):
                dy += 9
            placed.append(ey + dy / 72.0 * y_span / 3.0)
            ax.annotate(_cn_num(ey), (ex, ey),
                        textcoords="offset points", xytext=(4, dy),
                        fontsize=cs.FS_NOTE, fontweight="bold",
                        color=color)
        ticks = _tick_positions(len(dates), 3)
        ax.set_xticks(ticks)
        ax.set_xticklabels([dates[i][-5:] for i in ticks],
                           fontsize=cs.FS_TICK)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
        ax.yaxis.set_major_formatter(FuncFormatter(_cn_num))
        # 图例单列放在坐标区左上：接口名横排 3 个就要 300px+，
        # 比卡片还宽，constrained_layout 会把坐标区压成一条竖线（实测只剩 10px 宽）
        legend = ax.legend(loc="upper left", ncol=1, frameon=False,
                           handlelength=1.4, handletextpad=0.4,
                           borderaxespad=0.1, labelspacing=0.35)
        cs.style_legend(legend)
        cs.set_heading(fig, "多接口 CRC 走势对比",
                       "%s · %d 个接口 · %s ~ %s"
                       % (device, len(series), dates[0], dates[-1]))
        # 给 Rust UI 的结构化数据：以前没挂数据，对比图在 Rust 版直接消失
        fig._ntk_chart = {
            "kind": "line", "series": chart_series,
            "x_label": "日期（%s ~ %s）" % (dates[0][-5:], dates[-1][-5:]),
            "y_label": "每日差值（个）",
            "x_labels": [d[-5:] for d in dates],
        }
        return fig
