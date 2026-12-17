# -*- coding: utf-8 -*-
"""我加的这一层，把任务引擎 emit 的消息逐行写成 JSON 送到 stdout。

Rust 那边用子进程跑我这套 Python 逻辑（sidecar 模式），两边靠管道说话。
我刻意没碰任何工具和 core 的契约，改动只在入口这一侧，
这样原来的 tkinter 界面照常用，功能一点不受影响。
要兼容 Win7 的 Python 3.8，所以类型标注我不用 PEP604 和新版内建泛型。
"""
import json
import logging
import sys
import threading
import time
from enum import Enum
from typing import Any, Dict, List, Optional, TextIO

logger = logging.getLogger(__name__)

CONTROL = "__control__"  # 我给控制消息留的 type，跟工具那 7 种业务消息区分开


class _SafeEncoder(json.JSONEncoder):
    """序列化兜底：遇到塞不进 JSON 的对象我就标个类型，不让一条消息把整条协议流带崩。"""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, Enum):
            return obj.value
        # Figure 这类只活在进程里的对象我先标一下保命，真正的数据化交给 chart_data 去做
        return {"__unserializable__": "%s.%s" % (type(obj).__module__, type(obj).__name__)}


def encode_line(msg: Dict[str, Any]) -> str:
    # 我开 ensure_ascii=True，让协议线上只跑 ASCII，中文一律转成 \uXXXX。
    # 这个坑是真机上踩出来的：Windows 的 Python stdout 默认按 GBK 编码，
    # 中文出去就是 GBK 字节，Rust 拿 UTF-8 一读全是方块和怪字。
    # 转成转义序列后不管对面什么编码都安全，serde_json 解析时自己会还原回中文。
    return json.dumps(msg, ensure_ascii=True, cls=_SafeEncoder)


def prepare_for_bridge(msg: Dict[str, Any]) -> Dict[str, Any]:
    """写出前，我把 chart 消息里过不了进程的 Figure/render 换成结构化的 chartdata。

    工具和原来的 tkinter 界面我都不碰，Figure 还是照常生成，
    只是 bridge 这条输出流改成了数据。别的消息类型我原样放行。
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
        clean["chartdata_unavailable"] = True  # 图数据化不了我就告诉 Rust 一声，别让它干等
    return {"type": "chart", "payload": clean}


class BridgeRunner:
    """我用它把任务引擎的消息队列掏出来逐行写到 out，顺便监听 stdin 有没有 cancel。"""

    def __init__(self, engine, out: Optional[TextIO] = None,
                 cancel_fd: Optional[TextIO] = None):
        self.engine = engine
        self.out = out if out is not None else sys.stdout
        self.cancel_fd = cancel_fd  # 传 None 我就不管 stdin 了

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

    def run(self, timeout: Optional[float] = None,
            cancel_grace: float = 60.0) -> int:
        """我把整条消息流跑到结束，返回退出码，最后用一条控制消息把终态报出去。

        timeout 默认 None = 不限时：几百台设备低并发采集超过 1 小时很正常，
        以前写死 3600 秒会把长任务误杀判失败。显式传 timeout 时，超时先
        发 cancel 并等 cancel_grace 秒收尾落盘，而不是直接掐断。
        """
        from core.exit_codes import CLI_OK, CLI_PARTIAL, CLI_FAILED
        from core.task_engine import RUNNING, CANCELLING, SUCCEEDED, PARTIAL

        if self.cancel_fd is not None:
            t = threading.Thread(target=self._listen_cancel, name="bridge-stdin", daemon=True)
            t.start()

        deadline = (time.time() + timeout) if timeout else None
        grace_deadline = None
        while self.engine.state in (RUNNING, CANCELLING):
            self.engine.poll(self._emit_line)
            now = time.time()
            if deadline is not None and grace_deadline is None and now >= deadline:
                logger.warning("bridge 任务超时（%s 秒），下发取消并等待收尾", timeout)
                self.engine.cancel()
                grace_deadline = now + cancel_grace
            if grace_deadline is not None and now >= grace_deadline:
                logger.warning("取消后 %s 秒仍未收尾，放弃等待", cancel_grace)
                break
            time.sleep(0.02)
        # 收尾排空到队列为空再发终态：poll 每轮上限 500 条，
        # 以前只再排一轮，大结果集尾部消息会丢、界面行数与统计对不上
        for _ in range(10000):
            if self.engine.poll(self._emit_line) == 0:
                break

        state = self.engine.state
        if state == SUCCEEDED:
            code = CLI_OK
        elif state == PARTIAL:
            code = CLI_PARTIAL
        else:  # 失败、取消或其它状态我都当失败处理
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
                "tool_summary": dict(getattr(self.engine, "tool_summary", {}) or {}),
                "warnings": list(getattr(self.engine, "warnings", []) or []),
                "chart_files": list(getattr(self.engine, "chart_files", []) or []),
            },
        })
        return code


def export_manifest(reg, app_version: str) -> Dict[str, Any]:
    """我把工具清单连同每个 ParamSpec 字段一起导出去，Rust 靠它画工具树和表单。"""
    from core.registry import CATEGORY_ORDER

    tools: List[Dict[str, Any]] = []
    for t in reg.tools:
        params = []
        for p in (getattr(t, "params", None) or []):
            # options_provider 是个函数，塞不进 JSON，我先用静态 options 顶着。
            # 再挂个 dynamic_options 标记，Rust 切到这个工具时会自己去调 param_options 拉真选项。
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
