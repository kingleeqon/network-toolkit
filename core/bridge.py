# -*- coding: utf-8 -*-
"""我加的这一层，把任务引擎 emit 的消息逐行写成 JSON 送到 stdout。

Rust 那边用子进程跑我这套 Python 逻辑（sidecar 模式），两边靠管道说话。
我刻意没碰任何工具和 core 的契约，改动只在入口这一侧，
这样原来的 tkinter 界面照常用，功能一点不受影响。
要兼容 Win7 的 Python 3.8，所以类型标注我不用 PEP604 和新版内建泛型。
"""
import json
import logging
import os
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
    """我用它把任务引擎的消息队列掏出来逐行写到 out，并受理取消请求。

    取消通道有两条，语义一致（置位引擎 cancel_event、等工具在检查点
    收尾、终态 CANCELLED 落盘）：
    - 取消文件（主通道）：Rust 启动时经环境变量 NTK_CANCEL_FILE 给一个
      唯一路径，点取消就创建该文件，我轮询到就受理。stdin 必须在参数
      写完后关闭（真机证明管道保持打开会卡住 pandas import），所以
      不能靠 stdin 传取消，这是文件通道存在的原因。
    - stdin {"cmd":"cancel"}（兼容通道）：手工/旧调用方仍可用。
    受理后我立刻回一条 __control__ event=cancelling 确认，界面据此把
    状态切到「取消中」等终态，而不是猜。宽限（cancel_grace）内工具
    没收尾，我强行按 CANCELLED 落盘 summary 并结束进程流，Rust 那边
    再等一截才强杀进程树兜底——强杀是最后手段，不再是默认路径。
    """

    def __init__(self, engine, out: Optional[TextIO] = None,
                 cancel_fd: Optional[TextIO] = None,
                 cancel_file: Optional[str] = None):
        self.engine = engine
        self.out = out if out is not None else sys.stdout
        self.cancel_fd = cancel_fd  # 传 None 我就不管 stdin 了
        self.cancel_file = cancel_file or None
        self._write_lock = threading.Lock()   # stdin 线程与主循环都写协议流
        self._cancel_requested_at = None      # 首次受理取消的时刻（宽限计时）
        self._cancel_source = ""

    def _emit_line(self, msg: Dict[str, Any]) -> None:
        with self._write_lock:
            try:
                self.out.write(encode_line(prepare_for_bridge(msg)) + "\n")
                self.out.flush()
            except Exception:
                logger.exception("桥接写出消息失败")

    def request_cancel(self, source: str) -> bool:
        """受理一次取消并回确认。重复请求只认第一次（宽限不重置）。"""
        if self._cancel_requested_at is not None:
            return True
        if not self.engine.cancel():
            return False
        self._cancel_requested_at = time.time()
        self._cancel_source = source
        self._emit_line({
            "type": CONTROL,
            "payload": {
                "event": "cancelling",
                "state": "CANCELLING",
                "task_id": self.engine.task_id,
                "source": source,
            },
        })
        return True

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
                self.request_cancel("stdin")

    def _cancel_file_hit(self) -> bool:
        if not self.cancel_file:
            return False
        try:
            return os.path.exists(self.cancel_file)
        except Exception:
            return False

    def run(self, timeout: Optional[float] = None,
            cancel_grace: float = 45.0) -> int:
        """我把整条消息流跑到结束，返回退出码，最后用一条控制消息把终态报出去。

        timeout 默认 None = 不限时：几百台设备低并发采集超过 1 小时很正常，
        以前写死 3600 秒会把长任务误杀判失败。显式传 timeout 时，超时先
        发 cancel 并等 cancel_grace 秒收尾落盘，而不是直接掐断。
        用户取消同理：受理后等工具优雅收尾，宽限到期仍未收尾才强行
        按 CANCELLED 落盘（forced_cancel=true），不让界面无限等。
        """
        from core.exit_codes import CLI_OK, CLI_PARTIAL, CLI_FAILED, CLI_CANCELLED
        from core.task_engine import RUNNING, CANCELLING, SUCCEEDED, PARTIAL, CANCELLED

        if self.cancel_fd is not None:
            t = threading.Thread(target=self._listen_cancel, name="bridge-stdin", daemon=True)
            t.start()

        deadline = (time.time() + timeout) if timeout else None
        last_file_check = 0.0
        while self.engine.state in (RUNNING, CANCELLING):
            self.engine.poll(self._emit_line)
            now = time.time()
            if deadline is not None and now >= deadline:
                logger.warning("bridge 任务超时（%s 秒），下发取消并等待收尾", timeout)
                self.request_cancel("timeout")
                deadline = None
            if (self._cancel_requested_at is None
                    and now - last_file_check >= 0.1):
                last_file_check = now
                if self._cancel_file_hit():
                    logger.warning("收到取消文件，下发取消并等待收尾")
                    self.request_cancel("cancel_file")
            if (self._cancel_requested_at is not None
                    and now - self._cancel_requested_at >= cancel_grace):
                logger.warning("取消后 %s 秒工具仍未收尾，强行按已取消落盘",
                               cancel_grace)
                self.engine.force_cancelled(
                    "取消后 %s 秒工具未收尾，已按已取消落盘（在途项已放弃）"
                    % cancel_grace)
                break
            time.sleep(0.02)
        # 收尾排空到队列为空再发终态：poll 每轮上限 500 条，
        # 以前只再排一轮，大结果集尾部消息会丢、界面行数与统计对不上。
        # 强行收尾时 worker 迟到的 done 不再转发：summary 已封口，
        # done 里的统计口径可能已漂移，终态以 finished 控制消息为准。
        forced = bool(getattr(self.engine, "forced_cancel", False))

        def _drain(msg):
            if forced and str(getattr(msg.get("type"), "value", msg.get("type"))) == "done":
                return
            self._emit_line(msg)

        for _ in range(10000):
            if self.engine.poll(_drain) == 0:
                break

        state = self.engine.state
        if state == SUCCEEDED:
            code = CLI_OK
        elif state == PARTIAL:
            code = CLI_PARTIAL
        elif state == CANCELLED:
            code = CLI_CANCELLED
        else:  # 失败或其它状态我都当失败处理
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
                "cancelled": state == CANCELLED,
                "forced_cancel": forced,
            },
        })
        if self.cancel_file:
            try:
                os.remove(self.cancel_file)
            except Exception:
                pass  # Rust 侧 Drop 时还会清，删不掉不影响终态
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
