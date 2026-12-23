# -*- coding: utf-8 -*-
"""任务执行引擎（对应 PRD FR-106 / FR-109）。

模型：工具跑在 Worker 线程 → emit 投递到 Queue → 主线程 poll() 消费后更新 UI。
红线：Worker 线程内禁止操作 tkinter 控件。
"""
import logging
import threading
import uuid
from datetime import datetime
from queue import Empty, Queue
from typing import Callable, Dict, List, Optional

from core.errors import is_sensitive_key, map_fail_reason, redact_text
from core.message import DRAIN_LIMIT_PER_TICK, ItemStatus, MsgType, STATUS_TEXT
from core.result_writer import create_task_dirs, write_rows, write_summary
from core.task_context import TaskContext

logger = logging.getLogger(__name__)

IDLE = "IDLE"
RUNNING = "RUNNING"
CANCELLING = "CANCELLING"
SUCCEEDED = "SUCCEEDED"
PARTIAL = "PARTIAL"
FAILED = "FAILED"
CANCELLED = "CANCELLED"

TERMINAL_STATES = (SUCCEEDED, PARTIAL, FAILED, CANCELLED)


def _json_safe(value):
    """工具 summary 进 summary.json/bridge 前归一：只留 JSON 原生类型。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return str(value)


class TaskEngine:
    def __init__(self, output_base="output", app_version="0.1.0", operator="",
                 save_charts=False):
        # save_charts：CLI/无界面模式把 chart Figure 落盘 PNG；
        # GUI/bridge 内嵌渲染，默认不落盘，避免重复文件
        self.save_charts = bool(save_charts)
        self.queue = Queue()
        self.state = IDLE
        self.thread = None
        self.cancel_event = threading.Event()
        self.ctx = None
        self.tool = None
        self.params = {}
        self.task_id = ""
        self.output_dir = None
        self.columns = []
        self.rows = []
        self.row_statuses = []   # 与 rows 一一对应的状态（回填结果表要配色）
        self.stats = {"total": 0, "success": 0, "partial": 0, "fail": 0, "skipped": 0}
        self.fail_reason_count = {}
        self.output_base = output_base
        self.app_version = app_version
        self.operator = operator
        self._lock = threading.Lock()
        self._finalize_lock = threading.Lock()  # 终态只落一次（优雅收尾/强行收尾竞态）
        self._terminal = False       # 已进终态：迟到的结果/图表一律丢弃
        self.forced_cancel = False   # 取消宽限内工具没收尾、引擎强行落盘
        self._generation = 0         # 任务代次：强行收尾后的僵尸线程产出按代次丢弃
        self._closed = threading.Event()
        self._started_at = None
        self._errored = False
        self._tool_done_payload = None   # 工具 emit 的 done 只作摘要提示
        self._final_done_sent = False    # 引擎终态 done 只发一次
        self.tool_summary = {}   # 工具自报的真实工作量（设备数/记录数/图表数…）
        self.warnings = []       # 工具自报的部分完成原因（非空 -> PARTIAL）
        self.chart_files = []    # CLI 模式落盘的图表 PNG（相对 output_dir）

    # —— 生命周期 ——
    def start(self, tool, params):
        # CANCELLING 也不能 start：旧 worker 还没退出，新任务会与它
        # 共用 rows/stats/ctx，统计与落盘全串（S8）
        if self.state in (RUNNING, CANCELLING):
            raise RuntimeError("已有任务在执行")
        self.tool = tool
        self.params = params
        self.task_id = uuid.uuid4().hex
        self.columns = list(getattr(tool, "result_columns", []))
        self.rows = []
        self.row_statuses = []   # 与 rows 一一对应的状态（回填结果表要配色）
        self.stats = {"total": 0, "success": 0, "partial": 0, "fail": 0, "skipped": 0}
        self.fail_reason_count = {}
        self.cancel_event = threading.Event()
        self._closed = threading.Event()
        self._terminal = False
        self.forced_cancel = False
        self._started_at = datetime.now()
        self._errored = False
        self._tool_done_payload = None
        self._final_done_sent = False
        self.tool_summary = {}
        self.warnings = []
        self.chart_files = []

        self._generation += 1
        gen = self._generation
        self.output_dir = create_task_dirs(self.output_base, tool.id, self.task_id)
        self.ctx = TaskContext(
            self.task_id, self.output_dir,
            lambda t, p, _g=gen: self._emit(t, p, _gen=_g),
            logger, self.cancel_event)
        self.ctx._tool = tool

        self.state = RUNNING
        self.thread = threading.Thread(target=self._run, args=(gen, tool, params, self.ctx), name="task-worker", daemon=True)
        self.thread.start()
        return self.task_id

    def cancel(self):
        """下发取消：只置位信号，工具在检查点自行收尾，引擎判 CANCELLED。

        幂等：重复调用不重复刷日志（界面连点/文件+stdin 双通道都会进来）。
        返回 True 表示任务在跑且取消已受理。
        """
        if self.state in (RUNNING, CANCELLING):
            first = self.state == RUNNING
            self.state = CANCELLING
            self.cancel_event.set()
            if first:
                msg = "已下发取消指令，等待工具在检查点收尾…"
                self._emit(MsgType.LOG, {"level": "WARN", "msg": msg})
                if self.ctx is not None:
                    self.ctx._write_log("WARN", msg)
            return True
        return False

    def force_cancelled(self, reason=""):
        """取消宽限到期工具仍未收尾时强行落盘 CANCELLED 终态。

        在途线程无法安全杀掉，只能放弃：先封口（迟到的结果/图表丢弃，
        统计与 summary 一致），再按当前已完成部分写 summary/result，
        调用方（bridge/CLI）随后退出进程回收它们。已是终态返回 False。
        """
        if self.state in TERMINAL_STATES:
            return False
        self.cancel_event.set()
        self.state = CANCELLING
        self.forced_cancel = True
        note = reason or "取消后工具未在宽限内收尾，已按已取消落盘（在途项已放弃）"
        if note not in self.warnings:
            self.warnings.append(note)
        logger.warning(note)
        self._finalize()
        return self.state == CANCELLED

    def is_running(self):
        return self.state in (RUNNING, CANCELLING)

    # —— 消息 ——
    def _emit(self, type_, payload, _gen=None):
        """工具侧调用（可能来自多个工作线程），线程安全。未知类型丢弃并告警。"""
        try:
            t = MsgType(type_)
        except ValueError:
            logger.warning("未知消息类型，已丢弃：%s", type_)
            self.queue.put({"type": MsgType.LOG,
                            "payload": {"level": "WARN", "msg": "未知消息类型已丢弃：%s" % type_}})
            return

        if _gen is not None and _gen != self._generation:
            return  # 上一代任务的僵尸线程（强行收尾后迟到），别串进新任务
        if self._terminal and t in (MsgType.RESULT, MsgType.CHART,
                                     MsgType.PROGRESS, MsgType.HOSTSCAN,
                                     MsgType.DONE):
            # 强行收尾后在途线程迟到的产出：summary 已按封口时统计落盘，
            # 再收进来界面行数就和 summary 对不上，直接丢弃
            return
        if t == MsgType.RESULT:
            with self._lock:
                self.rows.append(list(payload.get("row", [])))
                status = payload.get("status")
                status_value = getattr(status, "value", status)
                self.row_statuses.append(status_value)
                self.stats["total"] += 1
                if status_value == ItemStatus.OK.value:
                    self.stats["success"] += 1
                elif status_value == ItemStatus.PARTIAL_OK.value:
                    # 部分成功：数据拿到了，但有附带问题（如配置备份失败）。
                    # 不算失败（设备数据本身是好的），但要单独计数，
                    # 否则整体状态会被误判成「有设备失败」
                    self.stats["partial"] += 1
                elif status_value == ItemStatus.SKIPPED.value:
                    self.stats["skipped"] += 1
                else:
                    self.stats["fail"] += 1
                    self.fail_reason_count[status_value] = self.fail_reason_count.get(status_value, 0) + 1
        if t == MsgType.ERROR:
            # 工具主动 emit error = 任务级失败（如参数非法、依赖缺失），
            # 以前 _errored 不置位，0 行时还会判 SUCCEEDED，退出码骗人
            self._errored = True
        if t == MsgType.CHART and self.save_charts:
            saved = self._save_chart_png(payload)
            if saved:
                payload = dict(payload)
                payload["chart_file"] = saved
        if t == MsgType.DONE:
            # 工具的 done 不直接进队列：工具可能 emit done 后又抛异常，
            # 或还有收尾落盘没做完。先扣下作摘要提示，等 worker 真正
            # 返回后由引擎发唯一终态 done（S8 竞态根源）
            self._tool_done_payload = payload
            summary = payload.get("summary") if isinstance(payload, dict) else None
            if isinstance(summary, dict):
                self.tool_summary = _json_safe(summary)
            warns = payload.get("warnings") if isinstance(payload, dict) else None
            if isinstance(warns, (list, tuple)):
                self.warnings = [str(w) for w in warns if str(w).strip()]
            elif warns:
                self.warnings = [str(warns)]
            return
        self.queue.put({"type": t, "payload": payload})

    def _save_chart_png(self, payload):
        """CLI 模式把 chart Figure 存成 PNG 到 output_dir/charts/。

        卡片图是按界面小尺寸画的，导出时放大 2 倍 + 150dpi 才清晰；
        保存后恢复原尺寸，不影响同一 Figure 后续内嵌渲染。
        文件名：序号_标题.png，标题经 Windows 安全清洗（中文保留）。
        返回相对 output_dir 的路径字符串，失败记 warning 并返回 ""。
        """
        fig = payload.get("figure") if isinstance(payload, dict) else None
        if fig is None or not hasattr(fig, "savefig"):
            return ""
        try:
            from infra.naming import safe_filename
            title = str(payload.get("title") or "图表")
            charts_dir = self.output_dir / "charts"
            charts_dir.mkdir(parents=True, exist_ok=True)
            name = "%02d_%s.png" % (len(self.chart_files) + 1,
                                    safe_filename(title, fallback="图表"))
            path = charts_dir / name
            orig = fig.get_size_inches()
            # 卡片图标题在界面卡片头上，Figure 本身没画标题；
            # 导出 PNG 时补上，否则图片脱离文件名就不知道是什么图
            artists = []
            try:
                if not fig._suptitle:
                    # 仪表盘风完整版：左对齐大号加粗标题 + 灰色副标题；
                    # 图自带 heading 用自带的，没有就用 payload 标题
                    from core import chart_style as cs
                    heading = getattr(fig, "_ntk_heading", None)
                    if heading and heading[0]:
                        artists = cs.draw_export_heading(fig)
                    else:
                        artists = cs.draw_export_heading(fig, title, "")
                fig.set_size_inches(orig[0] * 2, orig[1] * 2)
                fig.savefig(str(path), dpi=150, bbox_inches="tight",
                            pad_inches=0.15,
                            facecolor=fig.get_facecolor())
            finally:
                fig.set_size_inches(orig[0], orig[1])
                for artist in artists:
                    artist.remove()
            rel = "charts/" + name
            self.chart_files.append(rel)
            return rel
        except Exception as exc:
            self.warnings.append("图表落盘失败（%s）：%s"
                                 % (payload.get("title", ""), exc))
            return ""

    def poll(self, handler, limit=DRAIN_LIMIT_PER_TICK):
        """主线程调用：drain 队列并交给 handler(msg_dict)。返回本轮处理条数。"""
        count = 0
        while count < limit:
            try:
                msg = self.queue.get_nowait()
            except Empty:
                break
            # 先终结状态，再回调 handler：保证 handler 处理 DONE 时能读到最终 state
            # （否则 UI 在 DONE 消息里读到的还是 RUNNING，导致表单/按钮无法恢复）
            if msg.get("type") == MsgType.DONE:
                self._on_done(msg.get("payload", {}))
            handler(msg)
            count += 1
        return count

    def _on_done(self, _payload):
        self._finalize()

    # —— 执行体（Worker 线程）——
    def _run(self, gen=None, tool=None, params=None, ctx=None):
        # tool/params/ctx 在 start 时捕获传入：强行收尾后引擎可能已启动
        # 新任务，僵尸 worker 不能再读 self.tool 等共享字段串任务
        if gen is None:
            gen = self._generation
        tool = tool if tool is not None else self.tool
        params = params if params is not None else self.params
        ctx = ctx if ctx is not None else self.ctx

        def emit(t, p):
            self._emit(t, p, _gen=gen)

        try:
            emit(MsgType.LOG, {"level": "INFO", "msg": "任务开始：%s" % tool.name})
            tool.run(params, ctx, emit)
        except Exception as exc:
            from core.errors import ConfigError
            if gen == self._generation:
                self._errored = True
            if isinstance(exc, ConfigError):
                # 参数没配好（如没选目录）：只记一句中文理由，不打 traceback
                logger.error("任务参数错误：%s", exc)
                emit(MsgType.LOG, {"level": "ERROR",
                                   "msg": redact_text(str(exc))})
            else:
                logger.exception("批次级异常")
                emit(MsgType.ERROR, {
                    "code": "BATCH_ERROR",
                    "msg": "任务执行失败：%s" % redact_text(str(exc)),
                    "detail": "%s: %s" % (type(exc).__name__, redact_text(str(exc))),
                })
        finally:
            # worker 已返回（含异常路径）：此刻统计/错误标志才是最终值，
            # 发唯一终态 done。payload 沿用工具 done 的 summary（若有），
            # 否则用引擎统计。已被新任务取代的僵尸 worker 不发 done，
            # 免得把新任务误判终态。
            if gen == self._generation and not self._final_done_sent:
                self._final_done_sent = True
                payload = dict(self._tool_done_payload or
                               {"summary": dict(self.stats)})
                payload.setdefault("summary", dict(self.stats))
                payload["stats"] = dict(self.stats)
                payload["tool_summary"] = dict(self.tool_summary)
                payload["warnings"] = list(self.warnings)
                payload["chart_files"] = list(self.chart_files)
                self._closed.set()
                self.queue.put({"type": MsgType.DONE, "payload": payload})

    def _finalize(self):
        # 终态只落一次：优雅收尾（poll 到 DONE）与强行收尾（取消宽限到期）
        # 可能竞态，锁内先封口再判状态，summary/result/审计不会写两遍
        with self._finalize_lock:
            if self._terminal or self.state in TERMINAL_STATES:
                return
            self._terminal = True
            self._finalize_locked()

    def _finalize_locked(self):
        self._closed.set()
        with self._lock:
            # 快照：强行收尾时在途线程还在 emit，落盘口径以封口瞬间为准
            stats = dict(self.stats)
            rows = list(self.rows)
            row_statuses = list(self.row_statuses)
            fail_reason_count = dict(self.fail_reason_count)
        total = stats["total"]
        success = stats["success"]
        fail = stats["fail"]
        partial = stats.get("partial", 0)
        cancelled = self.cancel_event.is_set()

        if cancelled:
            self.state = CANCELLED
        elif self._errored:
            self.state = FAILED
        elif total > 0 and fail == 0 and partial == 0:
            self.state = SUCCEEDED
        elif total > 0 and success == 0 and partial == 0:
            self.state = FAILED
        elif total == 0:
            # 无 result 项：产图/纯落盘工具属正常；采集类工具 0 行说明没跑成
            ok_empty = getattr(self.tool, "empty_result_ok", True)
            self.state = SUCCEEDED if ok_empty else FAILED
            if not ok_empty:
                self._emit(MsgType.LOG, {
                    "level": "ERROR",
                    "msg": "未产生任何结果（0 条），判定为失败：请检查设备清单与参数"})
        else:
            self.state = PARTIAL
        if self.state == SUCCEEDED and self.warnings:
            # 工具自报部分完成（如历史不足、部分设备跳过）：跑出了东西，
            # 但不能报全成功骗人；也不判失败，成果仍可用
            self.state = PARTIAL

        # 敏感参数（password/pwd/token/credential 等）一律不进审计快照
        params_snapshot = {k: v for k, v in self.params.items()
                           if not is_sensitive_key(k)}
        summary = {
            "task_id": self.task_id,
            "tool_id": self.tool.id,
            "tool_version": getattr(self.tool, "version", ""),
            "api_version": getattr(self.tool, "api_version", "1.0"),
            "operator": self.operator,
            "started_at": self._started_at.isoformat(timespec="seconds") if self._started_at else "",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "status": self.state,
            "cancelled": bool(cancelled),
            "forced_cancel": bool(self.forced_cancel),
            # stats 是「结果行」口径：total=emit 的结果行数，不等于处理
            # 对象数（如 crc_compare 661 台设备只展示 175 行变化接口）。
            # 真实工作量看 tool_summary，字段含义由工具自报。
            "stats": stats,
            "stats_scope": "结果行统计（total/success/partial/fail/skipped "
                           "按结果行计数）；真实工作量见 tool_summary",
            "tool_summary": dict(self.tool_summary),
            "warnings": list(self.warnings),
            "chart_files": list(self.chart_files),
            "fail_reason_count": fail_reason_count,
            "params": params_snapshot,
            # 实际落盘的是 result.json（write_rows）；xlsx 只在用户导出时生成
            "result_file": "result.json",
            "app_version": self.app_version,
        }
        try:
            write_summary(self.output_dir, summary)
            # 结果行也落盘：定时任务是子进程，行不会回到界面
            write_rows(self.output_dir, self.columns, rows, row_statuses)
            self._write_audit(summary)
        except Exception as exc:
            self._emit(MsgType.LOG, {"level": "ERROR", "msg": "结果落盘失败：%s" % exc})
        detail = "结果行 成功 %d / 失败 %d / 跳过 %d" % (
            success, fail, stats["skipped"])
        if self.tool_summary:
            detail += "；工具统计 %s" % ", ".join(
                "%s=%s" % kv for kv in self.tool_summary.items())
        if self.chart_files:
            detail += "；图表已保存 %d 张（%s）" % (
                len(self.chart_files), "、".join(self.chart_files))
        end_level = "WARN" if (self.warnings or cancelled) else "INFO"
        end_msg = "任务结束：%s（%s）%s" % (
            self.state, detail,
            ("；部分完成：" + "；".join(self.warnings))
            if self.warnings else "")
        self._emit(MsgType.LOG, {"level": end_level, "msg": end_msg})
        if self.ctx is not None:
            # 终态行也进 run.log/error.log：只发界面消息的话，
            # 事后翻日志看不到任务是怎么结束的（取消尤其）
            self.ctx._write_log(end_level, end_msg)
            self.ctx.close()

    def _write_audit(self, summary):
        from core.result_writer import app_data_dir
        import json
        path = app_data_dir() / "audit.log"
        record = {
            "ts": summary["finished_at"],
            "operator": summary["operator"],
            "tool_id": summary["tool_id"],
            "tool_version": summary["tool_version"],
            "total": summary["stats"]["total"],
            "success": summary["stats"]["success"],
            "fail": summary["stats"]["fail"],
            "status": summary["status"],
            "tool_summary": summary.get("tool_summary") or {},
            "warnings": summary.get("warnings") or [],
            "output_dir": str(self.output_dir),
        }
        with open(str(path), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
