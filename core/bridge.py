# -*- coding: utf-8 -*-
"""跨进程桥接层：把任务引擎的 emit 消息流转成 stdout 逐行 JSON。

供 Rust UI 以子进程方式驱动 Python 逻辑层（sidecar 模式）。
不改动任何既有工具与 core 契约，仅在入口侧新增适配。
Python 3.8 兼容：不用 PEP604 联合类型与内建泛型。
"""
import json
import logging
import sys
import threading
import time
from enum import Enum
from typing import Any, Dict, List, Optional, TextIO

logger = logging.getLogger(__name__)

CONTROL = "__control__"  # 控制消息 type，区别于工具的 7 种业务消息


class _SafeEncoder(json.JSONEncoder):
    """序列化兜底：不可序列化对象降级为类型标记，绝不因单条消息崩掉协议流。"""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, Enum):
            return obj.value
        # matplotlib Figure 等进程内对象：本阶段仅保证不崩，数据化见后续 B4
        return {"__unserializable__": "%s.%s" % (type(obj).__module__, type(obj).__name__)}


def encode_line(msg: Dict[str, Any]) -> str:
    # ensure_ascii=True：协议线永远纯 ASCII（中文转 \uXXXX）。
    # Windows 上 Python stdout 默认 GBK，非转义中文会被编成 GBK 字节，
    # Rust 按 UTF-8 读就成了乱码/方块（真机踩过）。转义后任何编码都安全，
    # serde_json 解析时自动还原 Unicode。
    return json.dumps(msg, ensure_ascii=True, cls=_SafeEncoder)


def prepare_for_bridge(msg: Dict[str, Any]) -> Dict[str, Any]:
    """写出前把 chart 消息里的 Figure/render（不可跨进程）替换为结构化 chartdata。

    原工具与原 tkinter UI 完全不动：Figure 仍照常生成；只有 bridge 输出流改成数据。
    其它消息类型原样返回。
    """
    if not isinstance(msg, dict) or msg.get("type") != "chart":
        return msg
    from core.chart_data import to_chartdata
    payload = msg.get("payload") or {}
    data = to_chartdata(payload)
    clean = {
        "title": payload.get("title", ""),
        "key": payload.get("key", ""),
    }
    if data is not None:
        clean["chartdata"] = data
    else:
        clean["chartdata_unavailable"] = True  # 提示 Rust 端该图无法数据化
    return {"type": "chart", "payload": clean}


class BridgeRunner:
    """消费 TaskEngine 的消息队列，逐行写到 out；可选监听 stdin 的 cancel 指令。"""

    def __init__(self, engine, out: Optional[TextIO] = None,
                 cancel_fd: Optional[TextIO] = None):
        self.engine = engine
        self.out = out if out is not None else sys.stdout
        self.cancel_fd = cancel_fd  # None 表示不启用 stdin 监听

    def _emit_line(self, msg: Dict[str, Any]) -> None:
        try:
            self.out.write(encode_line(prepare_for_bridge(msg)) + "\n")
            self.out.flush()
        except Exception:
            logger.exception("桥接写出消息失败")

    def _listen_cancel(self) -> None:
        fd = self.cancel_fd
        if fd is None:
            return
        while True:
            try:
                line = fd.readline()
            except Exception:
                return
            if not line:  # EOF
                return
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except Exception:
                logger.warning("忽略非法 stdin 指令: %r", line[:120])
                continue
            if isinstance(cmd, dict) and cmd.get("cmd") == "cancel":
                self.engine.cancel()

    def run(self, timeout: float = 3600.0) -> int:
        """跑完整条消息流，返回进程退出码。终态通过控制消息回报。"""
        from core.exit_codes import CLI_OK, CLI_PARTIAL, CLI_FAILED
        from core.task_engine import RUNNING, CANCELLING, SUCCEEDED, PARTIAL

        if self.cancel_fd is not None:
            t = threading.Thread(target=self._listen_cancel, name="bridge-stdin", daemon=True)
            t.start()

        deadline = time.time() + timeout
        while self.engine.state in (RUNNING, CANCELLING) and time.time() < deadline:
            self.engine.poll(self._emit_line)
            time.sleep(0.02)
        self.engine.poll(self._emit_line)  # 收尾排空

        state = self.engine.state
        if state == SUCCEEDED:
            code = CLI_OK
        elif state == PARTIAL:
            code = CLI_PARTIAL
        else:  # FAILED / CANCELLED / 其它
            code = CLI_FAILED

        self._emit_line({
            "type": CONTROL,
            "payload": {
                "event": "finished",
                "state": state,
                "exit_code": code,
                "task_id": self.engine.task_id,
                "output_dir": str(self.engine.output_dir) if self.engine.output_dir else "",
                "stats": dict(self.engine.stats),
            },
        })
        return code


def export_manifest(reg, app_version: str) -> Dict[str, Any]:
    """导出工具清单（含全部 ParamSpec 字段），供 Rust 端渲染工具树与表单。"""
    from core.registry import CATEGORY_ORDER

    tools: List[Dict[str, Any]] = []
    for t in reg.tools:
        params = []
        for p in (getattr(t, "params", None) or []):
            # options_provider 是 callable，不可序列化；用静态 options 兜底。
            # dynamic_options 标记告诉 Rust UI：切换到本工具时调 param_options 拉取。
            params.append({
                "key": p.key, "label": p.label, "type": p.type,
                "required": bool(p.required),
                "default": p.default,
                "options": p.options or [],
                "dynamic_options": callable(getattr(p, "options_provider", None)),
                "ext": p.ext or "",
                "min": p.min, "max": p.max,
                "placeholder": p.placeholder or "",
                "help": p.help or "",
                "enabled_when": p.enabled_when,
                "span": p.span or 1,
                "multiline": bool(p.multiline),
            })
        tools.append({
            "id": t.id, "name": t.name, "version": t.version,
            "category": t.category,
            "description": getattr(t, "description", "") or "",
            "api_version": getattr(t, "api_version", "1.0"),
            "params": params,
            "result_columns": list(getattr(t, "result_columns", []) or []),
            "output_tabs": list(getattr(t, "output_tabs", []) or []),
            "show_kpi": bool(getattr(t, "show_kpi", True)),
            "empty_result_ok": bool(getattr(t, "empty_result_ok", True)),
            "device_list_no_credential": bool(getattr(t, "device_list_no_credential", False)),
            "wip": bool(getattr(t, "wip", False)),
            "result_files_param": getattr(t, "result_files_param", "") or "",
        })
    return {
        "app_version": app_version,
        "tool_api_version": "1.0",
        "tools": tools,
        "category_order": list(CATEGORY_ORDER),
        "load_errors": [{"file": f, "error": e} for f, e in reg.load_errors],
    }
