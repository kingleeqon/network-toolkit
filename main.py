# -*- coding: utf-8 -*-
"""网络运维工具箱入口，框架启动。

用法：
    python main.py                 # 启动 GUI
    python main.py --list-tools    # 列出已注册工具与加载错误
    python main.py --selftest      # 无界面冒烟：跑演示工具，验证全链路
    python main.py --cli <tool_id> key=value ...   # 无界面运行指定工具
"""
import argparse
import json
import logging
from logging.handlers import TimedRotatingFileHandler
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from core.exit_codes import CLI_CANCELLED, CLI_FAILED, CLI_OK, CLI_PARTIAL
from core.message import MsgType

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

APP_VERSION = "0.1.0"


_LOG_READY = False


def _prune_app_logs(log_dir, keep_days=30):
    """删掉过期的 app_*.log / daily_crc_*.log，避免常年堆积。"""
    try:
        cutoff = time.time() - keep_days * 86400
        for path in log_dir.glob("*.log*"):
            if not (path.name.startswith("app_") or path.name.startswith("daily_crc_")):
                continue
            if path.stat().st_mtime < cutoff:
                path.unlink()
    except Exception:
        pass


class _SafeRotatingFileHandler(TimedRotatingFileHandler):
    """轮转/写入失败时静默跳过的文件日志。

    Windows 上轮转是「改名 app.log → app.log.20261105」，若有别的进程
    （比如手动又开了一个工具箱实例）还握着旧句柄，改名会抛 WinError 32。
    默认行为是把整段「Logging error」堆栈打到 stderr，定时任务的运行
    日志面板会瞬间刷满。这里改成跳过本轮轮转继续写，现场日志不再刷屏。
    """

    def handleError(self, record):
        pass


def _setup_logging(cli_mode=False):
    """根日志：控制台 + logs/app.log（按天切分，保留 30 天）。

    cli_mode=True（定时任务的子进程）不挂共享文件日志：
        1. 子进程的 stdout/stderr 已被调度器接进界面「运行日志」，够查了；
        2. 多个进程同时握着 app.log，跨天轮转时改名必冲突（WinError 32），
           这是现场「运行日志刷满 PermissionError」的根因。
    双击/快捷方式启动 GUI 时没有控制台，若只配控制台 handler，logger 的输出
    （工具加载失败、定时配置写入失败、批次级异常）会直接丢掉，现场无从查起。
    重复调用是幂等的，不会重复挂 handler。
    """
    global _LOG_READY
    if _LOG_READY:
        return
    _LOG_READY = True
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # paramiko 每连一台就打 Connected / Authentication successful / Auth banner，
    # 600 台设备能把界面运行日志整屏刷满，真正的进度和结论全被淹没。
    # 提到 WARNING：连接失败/认证失败仍是 WARNING/ERROR，不会漏报。
    logging.getLogger("paramiko").setLevel(logging.WARNING)
    for h in list(root.handlers):
        root.removeHandler(h)
    if not cli_mode:
        try:
            log_dir = BASE_DIR / "logs"
            log_dir.mkdir(exist_ok=True)
            # 固定 app.log，按天切分备份（app.log.20261104），保留 30 天：
            # 现场只要认准 logs/app.log 一个路径
            fh = _SafeRotatingFileHandler(str(log_dir / "app.log"), when="midnight",
                                          backupCount=30, encoding="utf-8")
            fh.suffix = "%Y%m%d"
            fh.setFormatter(fmt)
            root.addHandler(fh)
            _prune_app_logs(log_dir)
        except Exception as exc:
            print("[WARN] 日志文件打开失败，本进程只输出到控制台：%s" % exc,
                  file=sys.stderr)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    logging.getLogger("app").info(
        "启动 v%s｜Python %s｜%s｜pid=%s｜mode=%s",
        APP_VERSION, sys.version.split()[0], BASE_DIR, os.getpid(),
        "cli" if cli_mode else "gui")


def _force_utf8_stdout():
    """把 stdin/stdout/stderr 摁成 UTF-8，给协议线再加一道保险。

    Windows 上管道默认按 locale 走 GBK：stdout 中文出去是 GBK 字节，
    Rust 用 UTF-8 读全是方块；stdin 更阴险——Rust 写 UTF-8 参数 JSON，
    Python 按 GBK 解，中文路径/密码直接变乱码甚至解码报错，
    而且只在没设 PYTHONUTF8 的入口（手动 --cli、旧调度）才发作。
    协议行本身 ensure_ascii 转义，这里兜住 print/日志/参数三条线。
    errors=replace：控制台实在编码不了的字也不能把进程打崩。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def list_tools(as_json=False):
    from core.registry import Registry
    reg = Registry(BASE_DIR / "tools")
    reg.discover()
    if as_json:
        # 这是给 Rust 生成工具树和表单用的清单，日志我让它走 stderr，别混进 stdout 污染协议
        from core.bridge import export_manifest
        _force_utf8_stdout()
        print(json.dumps(export_manifest(reg, APP_VERSION), ensure_ascii=True))
        return 0 if reg.tools else 1
    print("已注册工具：%d" % len(reg.tools))
    for t in reg.tools:
        print("  - [%s] %s (v%s) id=%s" % (t.category, t.name, t.version, t.id))
    if reg.load_errors:
        print("加载失败：%d" % len(reg.load_errors))
        for name, err in reg.load_errors:
            print("  ! %s -> %s" % (name, err))
    return 0 if reg.tools else 1


def selftest():
    """无 GUI 冒烟测试：验证队列、并发、异常隔离、结果落盘、summary.json。"""
    from core.message import MsgType
    from core.registry import Registry
    from core.task_engine import TaskEngine

    _setup_logging()
    reg = Registry(BASE_DIR / "tools")
    reg.discover()
    tool = reg.get("demo_scan")
    if tool is None:
        print("未找到 demo_scan 工具，自检失败")
        return 1

    engine = TaskEngine(output_base=str(BASE_DIR / "output"), app_version=APP_VERSION,
                        operator="selftest")
    params = {"count": 30, "concurrency": 8, "fail_rate": 20}
    print("启动任务：%s，参数 %s" % (tool.name, params))
    engine.start(tool, params)

    deadline = time.time() + 60
    while engine.state in ("RUNNING", "CANCELLING") and time.time() < deadline:
        engine.poll(lambda msg: _print_msg(msg))
        time.sleep(0.05)
    engine.poll(lambda msg: _print_msg(msg))

    print("\n—— 自检结果 ——")
    print("任务状态：%s" % engine.state)
    print("统计：%s" % engine.stats)
    print("失败原因分布：%s" % engine.fail_reason_count)
    print("结果行数：%d" % len(engine.rows))

    summary_path = Path(engine.output_dir) / "summary.json"
    ok = summary_path.exists() and engine.stats["total"] == 30
    print("summary.json：%s" % ("存在 [OK]" if summary_path.exists() else "缺失 [FAIL]"))
    print("结果目录：%s" % engine.output_dir)

    # 校验：失败项必须有原因、总数一致
    fail_rows = [r for r in engine.rows if r[3] not in ("成功", "部分成功")]
    print("失败行数：%d（应 > 0，验证异常隔离）" % len(fail_rows))

    loader_ok = _test_device_loader()
    if ok and len(fail_rows) > 0 and loader_ok:
        print("\n[OK] 自检通过：全链路可跑通（队列/并发/失败隔离/落盘/清单导入）")
        return 0
    print("\n[FAIL] 自检未通过")
    return 1


def _test_device_loader():
    """验证清单导入（CSV/TXT）与异常行识别。"""
    from infra.device_loader import load_devices

    sample_dir = BASE_DIR / "output" / "_sample"
    sample_dir.mkdir(parents=True, exist_ok=True)

    csv_path = sample_dir / "devices.csv"
    rows = [
        "IP,设备名,厂商,凭证",
        "192.168.1.1,core-1,huawei,default",
        "192.168.1.2,acc-1,cisco,default",
        "192.168.1.3,acc-2,h3c,default",
        "999.1.1.1,bad-ip,huawei,default",
        "192.168.1.1,dup-ip,huawei,default",
        "192.168.1.4,no-cred,huawei,",
    ]
    with open(str(csv_path), "w", encoding="utf-8") as f:
        f.write("\n".join(rows))
    devices, errors = load_devices(str(csv_path))
    print("\n—— 清单导入自检（CSV）——")
    print("有效设备：%d（期望 3）" % len(devices))
    for e in errors:
        print("  异常：%s" % e)

    txt_path = sample_dir / "devices.txt"
    with open(str(txt_path), "w", encoding="utf-8") as f:
        f.write("192.168.1.10\r\n192.168.1.11,备注设备\r\n")
    devices2, errors2 = load_devices(str(txt_path), default_credential_ref="default")
    print("TXT 有效设备：%d（期望 2）" % len(devices2))
    for e in errors2:
        print("  异常：%s" % e)

    ok = len(devices) == 3 and len(errors) == 3 and len(devices2) == 2
    print("清单导入自检：%s" % ("通过 [OK]" if ok else "未通过 [FAIL]"))
    return ok


def _print_msg(msg):
    type_ = msg.get("type")
    value = getattr(type_, "value", type_)
    payload = msg.get("payload", {})
    if value == MsgType.LOG:
        print("  [%s] %s" % (payload.get("level"), payload.get("msg")))
    elif value == MsgType.PROGRESS:
        print("  进度 %s/%s" % (payload.get("current"), payload.get("total")))
    elif value == MsgType.CHART:
        # CLI 无界面看不到内嵌图，引擎已把 PNG 落盘，这里报路径
        if payload.get("chart_file"):
            print("  [图表] %s -> %s" % (payload.get("title", ""),
                                          payload["chart_file"]))
    elif value == MsgType.DONE:
        print("  收到 done")


def _launch_gui():
    """启动 GUI。返回进程退出码。

    三个顺序不能换：
        1. 先设置 DPI 感知，进程级、不可撤销，且必须在 Window() 之前
        2. 再创建 Window（主题从用户偏好读取）
        3. 最后统一字体并校验 scaling
    """
    try:
        import ttkbootstrap
    except ImportError:
        print("缺少 ttkbootstrap，无法启动 GUI：")
        print("    pip install ttkbootstrap==1.17.0")
        print("当前可使用 --selftest 在无界面模式下验证框架。")
        return 1

    import ui.dpi as dpi

    dpi.set_dpi_awareness()  # 必须在创建任何 Tk 对象之前

    from ui.main_window import MainWindow, load_ui_pref

    pref = load_ui_pref()
    root = ttkbootstrap.Window(
        title="网络运维工具箱 v%s" % APP_VERSION,
        themename=pref["theme"],
        # 1180x760 是「标签在左」时代的默认值；改成语义化布局后，卡片头 +
        # KPI 条 + 标签置顶的表单 + 下划线页签比原来高约 100px，760 高会把
        # 参数区第三行和结果表同时挤成半截。1920×1080 上放得下 1240×860。
        size=(1240, 860),
        hdpi=True,
    )
    root.minsize(1000, 640)  # 避免窗口被缩到控件重叠
    dpi.configure_fonts(root)

    MainWindow(root, tools_dir=BASE_DIR / "tools",
               output_base=str(BASE_DIR / "output"), app_version=APP_VERSION)

    # 等窗口真正映射到屏幕后再校验，未映射时读到的 DPI 不可信
    root.update_idletasks()
    dpi.verify_scaling(root)
    root.mainloop()
    return 0


def _task_timeout_from_env():
    """可选任务超时（秒）：环境变量 NETWORK_TOOLKIT_TIMEOUT_SEC。

    未设置/非法/<=0 一律返回 None（不限时），长任务不被硬超时误杀。
    """
    raw = os.environ.get("NETWORK_TOOLKIT_TIMEOUT_SEC", "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _cancel_grace_from_env():
    """取消优雅收尾宽限（秒）。

    Rust 经 NTK_CANCEL_GRACE_SECS 告知它的强杀截止（默认 60 秒）；
    我必须在它动手前先强行落盘 CANCELLED，所以取 min(45, 截止-5)，
    下限 1 秒。未设置/非法时默认 45 秒。
    """
    raw = os.environ.get("NTK_CANCEL_GRACE_SECS", "").strip()
    if not raw:
        return 45.0
    try:
        kill_after = float(raw)
    except ValueError:
        return 45.0
    if kill_after <= 0:
        return 45.0
    return min(45.0, max(1.0, kill_after - 5.0))


def run_cli(tool_id, params):
    """无界面运行指定工具，返回退出码。params 为 dict。"""
    from core.registry import Registry
    from core.task_engine import TaskEngine

    _setup_logging()
    reg = Registry(BASE_DIR / "tools")
    reg.discover()
    tool = reg.get(tool_id)
    if tool is None:
        print("未找到工具：%s" % tool_id)
        print("可用工具请用 --list-tools 查看")
        return 1
    from core.params import normalize_params
    params, errors = normalize_params(tool, params)
    if errors:
        for err in errors:
            print("参数有误：%s" % err)
        return CLI_FAILED

    # CLI 无界面：图表必须落盘 PNG，否则用户只看到「生成了 N 张图」却拿不到图
    engine = TaskEngine(output_base=str(BASE_DIR / "output"), app_version=APP_VERSION,
                        operator="cli", save_charts=True)
    engine.start(tool, params)
    # 默认不限时（大批量采集超 1 小时正常，以前写死 3600 秒会误杀）；
    # 需要上限时设环境变量 NETWORK_TOOLKIT_TIMEOUT_SEC，超时先取消等收尾
    timeout = _task_timeout_from_env()
    deadline = (time.time() + timeout) if timeout else None
    grace_deadline = None
    try:
        while engine.state in ("RUNNING", "CANCELLING"):
            engine.poll(lambda msg: _print_msg(msg))
            now = time.time()
            if deadline is not None and grace_deadline is None and now >= deadline:
                print("任务超时（%s 秒），下发取消并等待收尾…" % timeout)
                engine.cancel()
                grace_deadline = now + 45
            if grace_deadline is not None and now >= grace_deadline:
                print("取消后 45 秒仍未收尾，强行按已取消落盘")
                engine.force_cancelled()
                break
            time.sleep(0.05)
    except KeyboardInterrupt:
        # Ctrl-C 不直接掐进程：先优雅取消等工具收尾落盘，宽限到期强行收尾
        print("\n收到 Ctrl-C，下发取消并等待收尾（再按一次强制退出）…")
        engine.cancel()
        grace_deadline = time.time() + 45
        try:
            while engine.state in ("RUNNING", "CANCELLING"):
                engine.poll(lambda msg: _print_msg(msg))
                if time.time() >= grace_deadline:
                    engine.force_cancelled()
                    break
                time.sleep(0.05)
        except KeyboardInterrupt:
            engine.force_cancelled("用户二次 Ctrl-C 强行结束，已按已取消落盘")
    for _ in range(10000):  # 收尾排空，别丢最后的消息
        if engine.poll(lambda msg: _print_msg(msg)) == 0:
            break

    print("\n—— 运行结果 ——")
    print("工具：%s（%s）" % (tool.name, tool.id))
    print("状态：%s" % engine.state)
    # stats 是结果行口径，tool_summary 才是真实工作量，两行分开写清
    print("结果行统计：%s" % engine.stats)
    if engine.tool_summary:
        print("工具统计：%s" % engine.tool_summary)
    for w in engine.warnings:
        print("部分完成：%s" % w)
    if engine.chart_files:
        print("图表文件：%s" % "、".join(engine.chart_files))
    if engine.output_dir:
        print("结果目录：%s" % engine.output_dir)
    # 退出码语义（core/exit_codes.py）：0=全部成功 2=部分成功（跑完但有失败项）
    # 3=已取消 1=失败/异常。定时任务据此区分「正常完成」「带错完成」「没跑成」
    if engine.state == "SUCCEEDED":
        return CLI_OK
    if engine.state == "PARTIAL":
        return CLI_PARTIAL
    if engine.state == "CANCELLED":
        return CLI_CANCELLED
    return CLI_FAILED


def run_bridge(tool_id, params):
    """Rust 把我当子进程调起来跑工具，靠的就是这个 JSON 消息流。

    stdout 我只写协议行（业务消息 + 控制消息），日志全甩到 stderr 去。
    取消走取消文件：Rust 经 NTK_CANCEL_FILE 给唯一路径，点取消就建文件，
    我轮询受理后回 event=cancelling 确认，工具优雅收尾后终态 CANCELLED
    （退出码 3）。stdin {"cmd":"cancel"} 仍兼容，但 Rust 必须在参数写完
    后关 stdin（管道保持打开会卡 pandas import），故文件是主通道。
    """
    from core.registry import Registry
    from core.task_engine import TaskEngine
    from core.bridge import BridgeRunner

    _force_utf8_stdout()  # Windows 默认 GBK 会把协议线的 UTF-8 毁掉，先摁住
    _setup_logging(cli_mode=True)  # 桥接子进程我不挂共享文件日志，日志只走 stderr
    reg = Registry(BASE_DIR / "tools")
    reg.discover()
    tool = reg.get(tool_id)
    if tool is None:
        # 找不到工具我也用控制消息报出去，保证 Rust 那边还能解析
        err = {"type": "__control__", "payload": {
            "event": "error", "msg": "未找到工具：%s" % tool_id}}
        print(json.dumps(err, ensure_ascii=True), flush=True)
        return CLI_FAILED
    from core.params import normalize_params
    params, errors = normalize_params(tool, params)
    if errors:
        err = {"type": "__control__", "payload": {
            "event": "error", "msg": "参数有误：%s" % "；".join(errors)}}
        print(json.dumps(err, ensure_ascii=True), flush=True)
        return CLI_FAILED

    engine = TaskEngine(output_base=str(BASE_DIR / "output"),
                        app_version=APP_VERSION, operator="bridge")
    engine.start(tool, params)
    runner = BridgeRunner(
        engine, out=sys.stdout, cancel_fd=sys.stdin,
        cancel_file=os.environ.get("NTK_CANCEL_FILE") or None)
    code = runner.run(timeout=_task_timeout_from_env(),
                      cancel_grace=_cancel_grace_from_env())
    # bridge 是单任务子进程，终态与 summary 已落盘。取消后被放弃的在途
    # 线程（run_parallel 的 executor 线程非 daemon）会在解释器退出时被
    # atexit join 卡住，界面迟迟收不到进程退出、以为还在跑；刷完协议流
    # 直接 _exit 回收，语义就是「在途项已放弃」。
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        logging.shutdown()
    except Exception:
        pass
    os._exit(code)


_MANAGE_ACTIONS = {
    "daily_config_get", "daily_config_set",
    "schedule_list", "schedule_set", "schedule_remove", "schedule_run_now",
    "credential_list", "credential_set", "credential_delete",
    "history_list", "history_load", "export_result", "param_options",
    # 文件选择器和结果目录那几个便捷操作（Rust UI 侧用）
    "device_list_preview", "list_output_files", "open_output_dir",
    # 参数区右侧的历史结果列表 + 双击载入
    "tool_list_files", "tool_load_file", "open_path",
    # 环境体检：缺包/缺文件/ping 被拦，一眼看清（不再靠猜）
    "self_check",
}


def run_bridge_action(action, params):
    """Rust 偶尔要临时问一句就走这儿，比如点了存活格让我做一次深度扫描。

    它跟 --bridge 那种长任务不一样：没有任务引擎也没有消息队列，
    我跑完直接吐一条消息加一条 control 终态就退出。stdout 照样只走协议行，日志进 stderr。
    """
    from core.bridge import encode_line
    from core.exit_codes import CLI_OK, CLI_FAILED

    _force_utf8_stdout()
    _setup_logging(cli_mode=True)

    # 管理类 action（定时/凭证等）：交给 bridge_actions，输出统一 action_result。
    from core import bridge_actions
    if action in _MANAGE_ACTIONS:
        result = bridge_actions.dispatch(action, params)
        print(encode_line({"type": "__action_result__", "payload": {
            "action": action, "ok": result.get("ok", False),
            "data": result.get("data", {}), "error": result.get("error", "")}}), flush=True)
        print(encode_line({"type": "__control__", "payload": {
            "event": "finished", "state": "SUCCEEDED" if result.get("ok") else "FAILED",
            "exit_code": CLI_OK if result.get("ok") else CLI_FAILED,
            "task_id": "", "output_dir": "", "stats": {}}}), flush=True)
        return CLI_OK if result.get("ok") else CLI_FAILED

    if action == "deep_scan":
        ip = str(params.get("ip", ""))
        if not ip:
            out = {"type": "hostscan", "payload": {
                "action": "deep", "ip": ip, "info": {"error": "缺少 ip"}}}
            print(encode_line(out), flush=True)
            return CLI_FAILED
        try:
            from infra import host_scan as hs
            info = hs.deep_scan(
                ip,
                ttl=int(params.get("ttl", 255) or 255),
                # Rust 侧参数全是字符串，"false" 不能用 bool() 解析（bool("false") 为 True，
                # 用户关了 SMB 探测还会去探 445）
                do_smb=str(params.get("smb", "")).strip().lower() in ("1", "true", "yes", "on"),
                do_ports=str(params.get("do_ports", "true")).strip().lower() not in ("0", "false", "no", "off", ""),
            )
        except Exception as exc:
            info = {"ip": ip, "error": "深度扫描失败：%s" % exc}
        print(encode_line({"type": "hostscan", "payload": {
            "action": "deep", "ip": ip, "info": info}}), flush=True)
        print(encode_line({"type": "__control__", "payload": {
            "event": "finished", "state": "SUCCEEDED", "exit_code": CLI_OK,
            "task_id": "", "output_dir": "", "stats": {}}}), flush=True)
        return CLI_OK

    # 未知 action
    print(encode_line({"type": "__control__", "payload": {
        "event": "error", "msg": "未知 bridge-action：%s" % action}}), flush=True)
    return CLI_FAILED


def run_scheduler_daemon():
    """常驻调度 sidecar 入口（Rust 界面拉起，界面关掉 stdin 关闭即退出）。

    检查间隔默认 30 秒；NTK_SCHEDULER_INTERVAL 可调（真机验证时设小
    一点不用干等），钳在 1~3600 秒，写错就用默认值。
    """
    from core.scheduler_daemon import run_scheduler_daemon as _run
    interval = None
    raw = os.environ.get("NTK_SCHEDULER_INTERVAL", "").strip()
    if raw:
        try:
            interval = min(3600.0, max(1.0, float(raw)))
        except ValueError:
            interval = None
    return _run(check_interval=interval)


def _parse_cli_params(args):
    """把 --cli 后的 key=value 解析为原始字符串 dict。

    不再猜类型（旧逻辑把文本 "123"/路径 "true" 悄悄改成 int/bool）：
    类型转换统一由 core.params.normalize_params 按 ParamSpec 做。
    """
    params = {}
    for item in args:
        if "=" not in item:
            print("忽略无效参数（应为 key=value）：%s" % item)
            continue
        key, _, value = item.partition("=")
        params[key] = value
    return params


def _parse_params_line(line):
    """解析 stdin 首行参数 JSON：{"cmd":"params","params":{...}} 或裸 dict。"""
    data = json.loads(line)
    if isinstance(data, dict) and isinstance(data.get("params"), dict):
        data = data["params"]
    if not isinstance(data, dict):
        raise ValueError("stdin 参数必须是 JSON 对象")
    return {str(k): v for k, v in data.items()}  # 类型归一化在入口统一做


def _read_params_stdin(stream=None):
    """从 stdin 读一行参数 JSON（--params-stdin）。

    敏感参数（凭证 secret/enable、password 型工具参数）走 stdin 管道，
    不进进程命令行（同机其他进程可读 argv）。bridge 模式读完首行后，
    后续行仍是 cancel 指令，同一 stream 继续用。
    """
    stream = stream if stream is not None else sys.stdin
    line = stream.readline()
    if isinstance(line, bytes):
        # 调用方给了二进制流：参数 JSON 约定 UTF-8，GBK 兜底兼容手工管道
        from core.textio import decode_bytes
        line = decode_bytes(line)
    if not line or not line.strip():
        return {}
    return _parse_params_line(line.strip())


def main():
    parser = argparse.ArgumentParser(description="网络运维工具箱")
    parser.add_argument("--list-tools", action="store_true", help="列出工具后退出")
    parser.add_argument("--selftest", action="store_true", help="无界面冒烟测试")
    parser.add_argument("--cli", metavar="TOOL_ID", help="无界面运行指定工具")
    parser.add_argument("--bridge", metavar="TOOL_ID", help="桥接模式：stdout 输出 JSON 消息流（供 Rust UI）")
    parser.add_argument("--list-tools-json", action="store_true", help="以 JSON 输出工具清单（供 Rust UI）")
    parser.add_argument("--bridge-action", metavar="ACTION", help="一次性桥接命令（供 Rust UI）：deep_scan")
    parser.add_argument("--scheduler-daemon", action="store_true",
                        help="常驻调度 sidecar（供 Rust UI）：界面开着时到点自动跑定时任务，"
                             "stdin/stdout 走 JSON 行协议")
    parser.add_argument("--params-stdin", action="store_true",
                        help="参数从 stdin 首行 JSON 读取（敏感参数不进命令行）")
    parser.add_argument("cli_args", nargs="*", help="--cli / --bridge / --bridge-action 参数，格式 key=value")
    args = parser.parse_args()

    # 统一在入口配日志：GUI 路径原先没有文件 handler，双击启动时日志全丢；
    # --cli 子进程走 cli_mode，不再和主程序抢 logs/app.log（跨天轮转冲突）
    if (args.cli or args.bridge or args.list_tools_json or args.bridge_action
            or args.scheduler_daemon or args.list_tools or args.selftest):
        # 所有无界面模式一律 UTF-8：--list-tools/--selftest 漏摁时，
        # 非中文代码页（cp1252）控制台打印中文直接 UnicodeEncodeError 崩掉
        _force_utf8_stdout()
    _setup_logging(cli_mode=bool(args.cli or args.bridge or args.list_tools_json
                                 or args.bridge_action or args.scheduler_daemon))

    if args.list_tools:
        return list_tools()
    if args.list_tools_json:
        return list_tools(as_json=True)
    if args.selftest:
        return selftest()
    def _params():
        if args.params_stdin:
            merged = _read_params_stdin()
            merged.update(_parse_cli_params(args.cli_args))
            return merged
        return _parse_cli_params(args.cli_args)

    if args.cli:
        return run_cli(args.cli, _params())
    if args.bridge:
        return run_bridge(args.bridge, _params())
    if args.bridge_action:
        return run_bridge_action(args.bridge_action, _params())
    if args.scheduler_daemon:
        return run_scheduler_daemon()

    return _launch_gui()


if __name__ == "__main__":
    sys.exit(main())
