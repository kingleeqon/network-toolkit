# -*- coding: utf-8 -*-
"""常驻调度 sidecar：Rust 界面开着期间由它负责到点触发定时任务。

以前 Rust 界面只有定时配置的增删改（一次性 bridge-action 进程），
没有常驻循环：界面开着到点也不会跑，「立即运行」更是拉起任务后
一次性进程就退出、把任务一起带走。Python 界面那边是进程内
SchedulerManager.start() 常驻。Rust 这边不重写一份调度逻辑，
而是把同一个 SchedulerManager 放进一个长驻子进程里：

    python main.py --scheduler-daemon

协议（stdin/stdout 各一行一条 JSON，stdout 只走协议行、日志进 stderr）：
- 入：{"cmd":"run_now","key":"<tool_id>"}  立即运行（手动，不占当日名额）
      {"cmd":"ping"}                       回一条 status
      {"cmd":"shutdown"} / stdin EOF       停调度循环后退出（正在跑的
                                           工具子进程不杀，让它跑完，
                                           与 Python 界面关闭语义一致）
- 出：{"type":"scheduler","payload":{"event": ...}}
      ready          已启动，本进程负责触发
      duplicate      已有另一实例负责触发，本进程随即以退出码 3 退出，
                     界面不要反复重启它
      log            调度日志行（含工具子进程输出）
      status         running 文案（心跳每几秒一条，界面显示已用时）
      run_now_result 立即运行的受理结果 ok/message
      run_done       一次运行结束 key/code/output_dir/run_at

单实例由 SchedulerManager 的文件锁保证（Rust 界面、Python 界面、
重复打开的界面之间只许一个触发）。兼容 Python 3.8，不需要管理员
权限，不碰系统计划任务；界面关掉 sidecar 就跟着退，定时随之停，
和 Python 界面「应用开着才有效」的口径一致。
"""
import json
import sys
import threading

EXIT_DUPLICATE = 3
HEARTBEAT_SECONDS = 5.0


def run_scheduler_daemon(stdin=None, stdout=None, manager=None,
                         check_interval=None,
                         heartbeat_seconds=HEARTBEAT_SECONDS):
    """跑常驻调度直到 stdin 关闭/shutdown。返回进程退出码。

    stdin/stdout/manager 可注入，单元测试用假时钟管理器 +
    短检查间隔直接验到点触发，不用真等。
    """
    from core.bridge import encode_line
    from core.scheduler import SchedulerManager

    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    emit_lock = threading.Lock()
    stopped = threading.Event()

    def emit(event, **fields):
        payload = {"event": event}
        payload.update(fields)
        line = encode_line({"type": "scheduler", "payload": payload})
        with emit_lock:
            try:
                stdout.write(line + "\n")
                stdout.flush()
            except (OSError, IOError, ValueError):
                # 界面已退出、管道断了：没人收事件就别再触发新任务
                stopped.set()

    if manager is None:
        manager = SchedulerManager(
            on_log=lambda line: emit("log", line=line),
            on_status=lambda text: emit("status", running=text),
            on_run_done=lambda key, lines, code, out_dir, run_at: emit(
                "run_done", key=key, code=code,
                output_dir=out_dir or "", run_at=run_at),
            check_interval=check_interval)
    else:
        # 注入的管理器（测试）也要把回调接到协议上
        manager.on_log = lambda line: emit("log", line=line)
        manager.on_status = lambda text: emit("status", running=text)
        manager.on_run_done = lambda key, lines, code, out_dir, run_at: emit(
            "run_done", key=key, code=code,
            output_dir=out_dir or "", run_at=run_at)

    if not manager.start():
        emit("duplicate",
             message="已有另一个程序实例在负责定时触发，本实例不重复执行")
        return EXIT_DUPLICATE
    emit("ready", running=manager.running_text())

    def heartbeat():
        # 状态心跳：界面靠它刷新「运行中已用时」，也证明 sidecar 还活着
        while not stopped.wait(heartbeat_seconds):
            emit("status", running=manager.running_text())

    threading.Thread(target=heartbeat, daemon=True).start()

    try:
        for raw in stdin:
            line = raw.strip() if isinstance(raw, str) else ""
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                emit("log", line="⚠ 调度 sidecar 收到无法解析的指令，已忽略")
                continue
            if not isinstance(cmd, dict):
                continue
            name = cmd.get("cmd")
            if name == "shutdown":
                break
            if name == "ping":
                emit("status", running=manager.running_text())
            elif name == "run_now":
                key = str(cmd.get("key") or "")
                ok, msg = manager.run_now(key, manual=True)
                emit("run_now_result", key=key, ok=bool(ok), message=msg)
            # 未知指令忽略：协议向前兼容，旧 sidecar 不因新指令崩掉
    except (OSError, IOError, ValueError):
        pass
    finally:
        stopped.set()
        manager.stop_all()
    return 0
