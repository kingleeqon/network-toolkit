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
        self._started_at = datetime.now()
        self._errored = False
        self._tool_done_payload = None
        self._final_done_sent = False
        self.tool_summary = {}
        self.warnings = []
        self.chart_files = []

        self.output_dir = create_task_dirs(self.output_base, tool.id, self.task_id)
        self.ctx = TaskContext(self.task_id, self.output_dir, self._emit, logger, self.cancel_event)
        self.ctx._tool = tool

        self.state = RUNNING
        self.thread = threading.Thread(target=self._run, name="task-worker", daemon=True)
        self.thread.start()
        return self.task_id

    def cancel(self):
        if self.state in (RUNNING, CANCELLING):
            self.state = CANCELLING
            self.cancel_event.set()
            self._emit(MsgType.LOG, {"level": "WARN", "msg": "已下发中止指令，等待在途设备返回…"})
            return True
        return False

    def is_running(self):
        return self.state in (RUNNING, CANCELLING)

    # —— 消息 ——
    def _emit(self, type_, payload):
        """工具侧调用（可能来自多个工作线程），线程安全。未知类型丢弃并告警。"""
        try:
            t = MsgType(type_)
        except ValueError:
            logger.warning("未知消息类型，已丢弃：%s", type_)
            self.queue.put({"type": MsgType.LOG,
                            "payload": {"level": "WARN", "msg": "未知消息类型已丢弃：%s" % type_}})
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
    def _run(self):
        try:
            self._emit(MsgType.LOG, {"level": "INFO", "msg": "任务开始：%s" % self.tool.name})
            self.tool.run(self.params, self.ctx, self._emit)
        except Exception as exc:
            status = map_fail_reason(exc)
            from core.errors import ConfigError
            if isinstance(exc, ConfigError):
                # 参数没配好（如没选目录）：只记一句中文理由，不打 traceback
                logger.error("任务参数错误：%s", exc)
                self._errored = True
                self._emit(MsgType.LOG, {"level": "ERROR",
                                         "msg": redact_text(str(exc))})
            else:
                logger.exception("批次级异常")
                self._errored = True
                self._emit(MsgType.ERROR, {
                    "code": "BATCH_ERROR",
                    "msg": "任务执行失败：%s" % redact_text(str(exc)),
                    "detail": "%s: %s" % (type(exc).__name__, redact_text(str(exc))),
                })
        finally:
            # worker 已返回（含异常路径）：此刻统计/错误标志才是最终值，
            # 发唯一终态 done。payload 沿用工具 done 的 summary（若有），
            # 否则用引擎统计。
            if not self._final_done_sent:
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
        if self.state in TERMINAL_STATES:
            return
        self._closed.set()
        total = self.stats["total"]
        success = self.stats["success"]
        fail = self.stats["fail"]
        partial = self.stats.get("partial", 0)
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
            # stats 是「结果行」口径：total=emit 的结果行数，不等于处理
            # 对象数（如 crc_compare 661 台设备只展示 175 行变化接口）。
            # 真实工作量看 tool_summary，字段含义由工具自报。
            "stats": dict(self.stats),
            "stats_scope": "结果行统计（total/success/partial/fail/skipped "
                           "按结果行计数）；真实工作量见 tool_summary",
            "tool_summary": dict(self.tool_summary),
            "warnings": list(self.warnings),
            "chart_files": list(self.chart_files),
            "fail_reason_count": dict(self.fail_reason_count),
            "params": params_snapshot,
            # 实际落盘的是 result.json（write_rows）；xlsx 只在用户导出时生成
            "result_file": "result.json",
            "app_version": self.app_version,
        }
        try:
            write_summary(self.output_dir, summary)
            # 结果行也落盘：定时任务是子进程，行不会回到界面
            write_rows(self.output_dir, self.columns, self.rows,
                       self.row_statuses)
            self._write_audit(summary)
        except Exception as exc:
            self._emit(MsgType.LOG, {"level": "ERROR", "msg": "结果落盘失败：%s" % exc})
        detail = "结果行 成功 %d / 失败 %d / 跳过 %d" % (
            success, fail, self.stats["skipped"])
        if self.tool_summary:
            detail += "；工具统计 %s" % ", ".join(
                "%s=%s" % kv for kv in self.tool_summary.items())
        if self.chart_files:
            detail += "；图表已保存 %d 张（%s）" % (
                len(self.chart_files), "、".join(self.chart_files))
        self._emit(MsgType.LOG, {
            "level": "WARN" if self.warnings else "INFO",
            "msg": "任务结束：%s（%s）%s" % (
                self.state, detail,
                ("；部分完成：" + "；".join(self.warnings))
                if self.warnings else ""),
        })
        if self.ctx is not None:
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
