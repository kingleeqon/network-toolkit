# -*- coding: utf-8 -*-
"""批量 Ping 检测（FR-205）。

网络层可达性与链路质量：丢包率、延迟、抖动；支持单/多主机、网段展开、
设备清单四种输入，系统 ping / pythonping 双引擎自动降级。
Python 3.8 兼容。
"""
import threading
import time

from core.errors import DependencyMissing
from core.message import ItemStatus
from core.tool_base import BaseTool, ParamSpec
from infra.ping_runner import (
    MAX_TARGETS_CONTINUOUS, PingResult, build_engine, parse_targets,
)

# 延迟图最多画多少条线：254 个目标全画上去，颜色循环重复 + 图例挤成一团，
# 曲线本身也糊成一片看不出哪个是哪个。超出的目标仍有结果行可查。
MAX_LATENCY_LINES = 12
# 丢包率柱状图最多画多少根柱子（按丢包率从高到低取前 N）
MAX_LOSS_BARS = 30


def _choice(value, label):
    return {"value": value, "label": label}


class PingCheckTool(BaseTool):
    id = "ping_check"
    name = "批量 Ping 检测"
    version = "1.1.0"
    category = "检测类"
    description = "批量验证网络层可达性与链路质量（丢包/延迟/抖动），支持网段展开与 IPv6"

    params = [
        ParamSpec(key="target_mode", label="输入模式", type="choice", default="单主机",
                  options=[_choice("单主机", "单主机"), _choice("多主机", "多主机"),
                           _choice("网段", "网段"), _choice("设备清单", "设备清单")]),
        ParamSpec(key="single_target", label="主机或 IP", type="text",
                  placeholder="如 192.168.1.1 或 device.example.com",
                  help="单主机模式：一个 IP 或域名",
                  enabled_when={"target_mode": ["单主机"]}),
        ParamSpec(key="multi_targets", label="主机/IP 列表", type="text",
                  placeholder="逗号/分号/换行分隔，自动去重",
                  help="多主机模式：分隔符 , ; 换行",
                  # 多串 IP 挤在一格里看不全：横跨两列 + 多行文本框，
                  # 支持逗号/分号/换行分隔，一屏能看十几行
                  span=2, multiline=True,
                  enabled_when={"target_mode": ["多主机"]}),
        ParamSpec(key="cidr", label="网段", type="text",
                  placeholder="192.168.1.0/24 或 192.168.1.1-254",
                  help="网段模式：CIDR 或起止 IP；IPv6 如 2001:db8::/120，最多展开 254 个",
                  enabled_when={"target_mode": ["网段"]}),
        ParamSpec(key="devices", label="设备清单", type="device_list", required=False,
                  ext=".xlsx;.csv;.txt", help="设备清单模式：取清单里的 IP 列",
                  enabled_when={"target_mode": ["设备清单"]}),
        ParamSpec(key="engine", label="Ping 引擎", type="choice", default="系统ping",
                  options=[_choice("系统ping", "系统ping"), _choice("pythonping", "pythonping")],
                  help="系统 ping 不支持精确发包间隔；pythonping 更精确但可能需管理员权限。首选不可用时自动降级"),
        ParamSpec(key="run_mode", label="运行模式", type="choice", default="指定包数",
                  options=[_choice("指定包数", "指定包数"), _choice("持续ping", "持续ping")],
                  help="指定包数：每目标固定包数，几秒出结果；持续 ping：按持续时长发包，"
                       "结果行在时长结束后才出（期间看图表与日志进度）"),
        ParamSpec(key="packet_size", label="发送包大小(字节)", type="int", default=64, min=32, max=1024),
        ParamSpec(key="ttl", label="TTL", type="int", default=255, min=1, max=255),
        ParamSpec(key="timeout_ms", label="超时(ms)", type="int", default=500, min=100, max=2000),
        ParamSpec(key="interval_ms", label="Ping 间隔(ms)", type="int", default=1500, min=100, max=10000,
                  help="系统 ping 下只能近似控制；精确间隔请用 pythonping"),
        ParamSpec(key="dns_attempts", label="DNS 查询次数", type="int", default=3, min=1, max=5),
        ParamSpec(key="chart_refresh_ms", label="图表更新间隔(ms)", type="int", default=500, min=100, max=5000,
                  help="实时图表的刷新频率，两种运行模式都生效"),
        ParamSpec(key="duration_sec", label="持续时长(秒)", type="int", default=60, min=1, max=3600,
                  help="仅持续 ping 模式生效",
                  enabled_when={"run_mode": ["持续ping"]}),
        ParamSpec(key="packet_count", label="每目标包数", type="int", default=4, min=1, max=20,
                  help="仅指定包数模式生效",
                  enabled_when={"run_mode": ["指定包数"]}),
        ParamSpec(key="concurrency", label="并发数", type="int", default=20, min=1, max=100),
    ]

    # 运行时会 emit 实时图表（延迟走势 / 丢包率 / 最差目标详情），必须声明 chart 标签页
    output_tabs = ["result", "chart", "log", "summary"]
    # Ping 的目标是 IP/域名，不是"设备"；隐藏通用 KPI 条，
    # 避免把目标数标成"设备总数"造成误解。统计仍在结果表/图表里。
    show_kpi = False
    # Ping 只用清单里的 IP，不需要 SSH 凭证（预览与运行都不校验）
    device_list_no_credential = True

    result_columns = [
        "目标", "解析IP", "IP版本", "设备名", "引擎",
        "发包", "收包", "丢包率(%)", "抖动(ms)",
        "最小延迟(ms)", "平均延迟(ms)", "最大延迟(ms)",
        "Ping判定", "状态", "耗时(ms)", "失败原因",
    ]

    empty_result_ok = False

    def validate_params(self, params):
        mode = str(params.get("target_mode") or "单主机")
        need = {
            "单主机": "single_target", "多主机": "multi_targets",
            "网段": "cidr", "设备清单": "devices",
        }.get(mode)
        if need and not str(params.get(need) or "").strip():
            return "请填写「%s」模式的输入内容" % mode
        return ""

    @staticmethod
    def _verdict_status(verdict):
        """Ping判定 → 框架侧 ItemStatus（FR-205 §5.2）。"""
        return {
            "可达": ItemStatus.OK,
            "部分丢包": ItemStatus.PARTIAL_OK,
            "不可达": ItemStatus.FAIL_TIMEOUT,
            "解析失败": ItemStatus.FAIL_PARSE,
            "执行异常": ItemStatus.FAIL_UNKNOWN,
        }.get(verdict, ItemStatus.FAIL_UNKNOWN)

    @staticmethod
    def _result_row(res):
        t = res.target
        return [
            t.raw or t.ip, t.ip or "-", ("IPv%d" % t.version) if t.version else "-",
            t.device_name, res.engine,
            res.sent, res.received, res.loss_pct, res.jitter,
            res.rtt_min if res.rtt_min is not None else "-",
            res.rtt_avg if res.rtt_avg is not None else "-",
            res.rtt_max if res.rtt_max is not None else "-",
            res.verdict, "", res.elapsed_ms, res.fail_reason,
        ]

    def run(self, params, ctx, emit):
        target_mode = str(params.get("target_mode") or "单主机")
        run_mode = str(params.get("run_mode") or "持续ping")

        def warn(msg):
            ctx.log(msg, level="WARN")

        # 设备清单模式：Ping 只用 IP，不需要 SSH 凭证。通用加载器会强制要求
        # 「凭证」列，否则整份清单 0 台、任务直接 FAILED，对纯网络检测是
        # 无意义的前置条件。这里给一个占位默认引用绕开凭证校验；采集/备份等
        # 真正需要登录的工具仍走 ctx.load_devices 的严格校验。
        load_devices = None
        if target_mode == "设备清单":
            def load_devices(path):
                from infra.device_loader import load_devices as _load
                devices, errors = _load(path, default_credential_ref="default")
                for e in errors:
                    warn("清单异常：%s" % e)
                return devices
        try:
            targets = parse_targets(params, load_devices=load_devices, warn=warn)
        except ValueError as exc:
            emit("error", {"msg": str(exc)})
            return

        if not targets:
            emit("error", {"msg": "没有可检测的目标"})
            return

        if run_mode == "持续ping" and len(targets) > MAX_TARGETS_CONTINUOUS:
            emit("error", {"msg": "持续 ping 最多 %d 个目标（当前 %d），请缩小网段或改用指定包数模式"
                           % (MAX_TARGETS_CONTINUOUS, len(targets))})
            return

        # —— 引擎选择与自动降级 ——
        preferred = str(params.get("engine") or "系统ping")
        fallback = "pythonping" if preferred == "系统ping" else "系统ping"

        def try_engine(name):
            """构造 + 依赖预检；不可用返回 None（而不是留到 probe 时才炸）。"""
            try:
                eng = build_engine(name)
                # 兼容旧版/第三方/测试用引擎：没有预检方法就当作可用
                check = getattr(eng, "check_available", None)
                if check is not None and not check():
                    raise DependencyMissing("%s 引擎依赖未安装" % eng.name)
                return eng
            except DependencyMissing:
                return None

        runner = try_engine(preferred)
        if runner is None:
            fallback_runner = try_engine(fallback)
            if fallback_runner is not None:
                emit("log", {"level": "WARN",
                             "msg": "%s 引擎不可用，已切换 %s" % (preferred, fallback)})
                preferred = fallback
                runner = fallback_runner
            else:
                emit("error", {"msg": "两个 Ping 引擎都不可用，请检查依赖"})
                return

        ctx.log("开始 Ping 检测：%d 个目标，模式=%s，引擎=%s"
                % (len(targets), run_mode, runner.name))

        # —— 实时图表 ——
        # 两种运行模式都要出图：指定包数模式下 on_packet 同样逐包回调
        # （引擎已改为逐包调用），原来只在持续 ping 模式启用，
        # 导致选了「指定包数」图表页永远是空白。
        #
        # 刷新的关键：每帧不新建 Figure，只把数据交给主线程，
        # 由主线程在同一个 Figure 上原地重画（ChartView.update_figure）。
        # 新建 Figure 必须销毁重建 Tk canvas，每 500ms 一次就表现为"图表一直闪"。
        series_by_target = {}       # key=target.ip -> (label, [(seq, rtt), ...])
        results_by_target = {}      # key=target.ip -> (label, PingResult)
        data_lock = threading.Lock()
        dirty = threading.Event()   # 有新包/有新结果 → 唤醒图表线程
        order = dict((t.key, i) for i, t in enumerate(targets))  # 图中线条顺序跟目标顺序一致
        packet_counts = {}          # key -> [已发, 已收]（持续模式进度日志用）
        progress_state = {"last_log": time.time(), "started": time.time()}
        chart_stop = threading.Event()
        refresh_ms = max(100, int(params.get("chart_refresh_ms", 500) or 500))
        chart_key = "ping_latency"
        loss_key = "ping_loss"
        detail_key = "ping_detail"
        # 丢包率/详情图变化慢、柱子多，没必要跟着延迟图刷新
        slow_sec = max(2.0, refresh_ms / 1000.0 * 4)
        figs = {}                   # key -> Figure（只建一次，之后原地重画）

        def _charts():
            from ui import ping_chart
            return ping_chart

        def _fig(key, width=7.2, height=3.2):
            fig = figs.get(key)
            if fig is None:
                fig = _charts().new_figure(width, height)
                figs[key] = fig
            return fig

        def on_packet(target, seq, rtt):
            with data_lock:
                counts = packet_counts.setdefault(target.key, [0, 0])
                counts[0] += 1
                if rtt is not None:
                    counts[1] += 1
                    label, pts = series_by_target.get(
                        target.key, (target.label, []))
                    pts.append((seq, rtt))
                    series_by_target[target.key] = (label, pts)
                total_sent = sum(c[0] for c in packet_counts.values())
                total_recv = sum(c[1] for c in packet_counts.values())
            dirty.set()
            # 持续模式结果行要等时长结束才出：每 10 秒报一次发/收进度，
            # 用户能确认任务在跑、包在回，而不是对着空结果表猜
            now = time.time()
            if (run_mode == "持续ping"
                    and now - progress_state["last_log"] >= 10):
                progress_state["last_log"] = now
                ctx.log("Ping 进行中：已运行 %d 秒，累计发包 %d、收包 %d"
                        "（结果行在持续时长结束后生成）"
                        % (int(now - progress_state["started"]),
                           total_sent, total_recv))

        def latency_data():
            """延迟走势的数据：[{label, [(seq, rtt), ...]}, ...] + 无回包目标。

            完全没有回包的目标（100% 丢包）也要出现在图上：
            用户填了 3 个 IP，图上只画 2 条线时，会以为图漏了一个目标，
            实际是第三个一个包都没回来。这种目标在线上画不出点，
            就用图例条目 + 底部一条红线标出来。
            """
            with data_lock:
                items = [(order.get(k, len(order)), label, list(pts))
                         for k, (label, pts) in series_by_target.items() if pts]
                replied = set(k for k, (_, pts) in series_by_target.items() if pts)
            no_reply_all = [t.label for t in targets
                            if t.key not in replied and not t.resolve_error]
            if not items:
                if not no_reply_all:
                    return None, ""
                return ({"series": [], "no_reply": no_reply_all[:5]},
                        "Ping 延迟走势（全部目标无回包）")
            items.sort(key=lambda it: it[0])
            total = len(items)
            items = items[:MAX_LATENCY_LINES]
            title = "Ping 延迟走势"
            if total > len(items):
                title += "（前 %d/%d 个目标）" % (len(items), total)
            if no_reply_all:
                title += "（%d 个目标无回包）" % len(no_reply_all)
            # 图例最多放得下 MAX_LEGEND 条，多的只在标题里报数（结果表里全都有）
            return ({"series": [(label, pts) for _, label, pts in items],
                     "no_reply": no_reply_all[:5]}, title)

        def loss_data():
            with data_lock:
                items = list(results_by_target.values())
            if not items:
                return None, ""
            pairs = [(label, float(res.loss_pct or 0.0)) for label, res in items]
            pairs.sort(key=lambda kv: -kv[1])
            total = len(pairs)
            pairs = pairs[:MAX_LOSS_BARS]
            title = "丢包率对比"
            if total > len(pairs):
                title += "（丢包最高 %d/%d 个目标）" % (len(pairs), total)
            return pairs, title

        def detail_data():
            """挑一个目标出 RTT 明细图：丢包最高优先，其次平均延迟最高。

            只在有回包的目标里挑：100% 丢包的目标没有点可画，
            画出来就是一张空白坐标轴（用户看到会以为图坏了），
            那种情况用丢包率图 + 结果表看就够了。
            单目标时延迟走势图已经把这条曲线画出来了，详情图只是重复，所以不出。
            """
            with data_lock:
                items = [(label, res) for label, res in results_by_target.values()
                         if getattr(res, "series", None)]
            if len(items) < 2:
                return None, ""
            label, worst = max(
                items, key=lambda kv: (float(kv[1].loss_pct or 0.0),
                                       float(kv[1].rtt_avg or 0.0)))
            return worst, "目标详情：%s" % label

        def latency_payload():
            raw, title = latency_data()
            if raw is None:
                return None
            # 只投递"纯数据 + 渲染函数"，Figure 由主线程原地重画
            return {"key": chart_key, "title": title, "figure": _fig(chart_key),
                    "render": _charts().draw_latency, "raw": raw}

        def loss_payload():
            raw, title = loss_data()
            if raw is None:
                return None
            return {"key": loss_key, "title": title, "figure": _fig(loss_key),
                    "render": _charts().draw_loss, "raw": raw}

        def detail_payload():
            raw, title = detail_data()
            if raw is None:
                return None
            return {"key": detail_key, "title": title,
                    "figure": _fig(detail_key, 7.2, 2.6),
                    "render": _charts().draw_detail, "raw": raw}

        def chart_loop():
            """数据一有变化就刷帧（受 chart_refresh_ms 节流），不碰 Tk。

            原来是固定 sleep(refresh_ms) 再刷：指定包数这种几秒钟就跑完的任务，
            第一帧还没到就结束了，用户只能在最后看到图。改成事件驱动后，
            第一包回来就会出首帧，之后按间隔节流，图是"一点点长出来"的。
            """
            last_fast = 0.0
            last_slow = 0.0
            while not chart_stop.is_set():
                if not dirty.wait(0.3):
                    continue            # 没有新数据，不白刷一帧
                dirty.clear()
                if chart_stop.is_set():
                    break
                now = time.time()
                gap = refresh_ms / 1000.0 - (now - last_fast)
                if gap > 0 and chart_stop.wait(gap):
                    break               # 节流；中途被 stop 打断
                now = time.time()
                last_fast = now
                try:
                    pay = latency_payload()
                    if pay:
                        emit("chart", pay)
                    if now - last_slow >= slow_sec:
                        last_slow = now
                        for build in (loss_payload, detail_payload):
                            pay = build()
                            if pay:
                                emit("chart", pay)
                except Exception as exc:
                    # 图表挂了不能影响 ping 本身：记一条日志、停掉刷新即可
                    ctx.log("图表刷新已停止：%s" % exc, level="WARN")
                    return

        chart_thread = threading.Thread(target=chart_loop, name="ping-chart")
        chart_thread.daemon = True
        chart_thread.start()

        def worker(target):
            if ctx.cancel_event.is_set():
                raise RuntimeError("已取消")
            if target.resolve_error or not target.ip:
                res = PingResult(
                    target=target, engine=runner.name, sent=0,
                    verdict="解析失败",
                    fail_reason=target.resolve_error or "目标解析失败")
                with data_lock:
                    results_by_target[target.key] = (target.label, res)
                dirty.set()
                return self._result_row(res), self._verdict_status(res.verdict)
            try:
                res = runner.probe(
                    target, params, ctx.cancel_event,
                    on_packet=lambda seq, rtt, t=target: on_packet(t, seq, rtt))
            except DependencyMissing:
                raise
            except Exception as exc:
                # 引擎异常：执行异常也要出结果行，不整批中断
                res = PingResult(target=target, engine=runner.name, sent=1,
                                 verdict="执行异常", fail_reason=str(exc)[:200])
            with data_lock:
                results_by_target[target.key] = (target.label, res)
            dirty.set()             # 目标跑完 → 丢包率/详情图的数据也变了
            return self._result_row(res), self._verdict_status(res.verdict)

        try:
            ctx.run_parallel(targets, worker, result_columns=self.result_columns,
                             max_workers=int(params.get("concurrency", 20)),
                             item_label=lambda t: t.label)
        finally:
            chart_stop.set()
            chart_thread.join(timeout=2)

        # 结束时补发最终图：短线任务可能一帧都没刷到，尾部几个包也必须画进去
        for build in (latency_payload, loss_payload, detail_payload):
            try:
                pay = build()
            except Exception:
                pay = None
            if pay:
                emit("chart", pay)
        emit("done", {"summary": {"total": len(targets)}})
