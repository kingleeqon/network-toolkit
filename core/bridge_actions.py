# -*- coding: utf-8 -*-
"""Rust 界面主动来问的那些管理命令，我都收在这儿：定时配置、总览、凭证管理。

加密、调度、写盘这些活儿还是交给 Python 原有的模块去干，Rust 那边只管画界面。
每个 action 我吐一条 __action_result__ JSON，最后那条 control 终态由 main 补上。
有一条我盯得特别紧：凭证密码这种敏感值绝不回明文，credential_get 只给用户名之类的元信息。
兼容 Python 3.8。
"""
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from core.textio import atomic_write_text, load_json_adaptive

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent


def _daily_config_path() -> Path:
    return BASE_DIR / "scripts" / "daily_config.json"


def _load_daily() -> Dict[str, Any]:
    p = _daily_config_path()
    try:
        data = load_json_adaptive(p)  # 容忍记事本 GBK 保存
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.error("daily_config.json 读取失败，按空配置处理：%s", exc)
        return {}


def _save_daily(cfg: Dict[str, Any]) -> None:
    atomic_write_text(_daily_config_path(),
                      json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")


def _scheduler():
    from core.scheduler import SchedulerManager
    return SchedulerManager()


def _schedule_data() -> Dict[str, Any]:
    """定时总览要的数据：每条任务的时间、是否启用、状态、下次跑的时间、上次结果，我挨个装好。"""
    sm = _scheduler()
    out = []
    for key, item in sm.entries().items():
        nxt = sm.next_run_at(key)
        out.append({
            "key": key,
            "title": sm.title_of(key),
            "at": item.get("at", ""),
            "enabled": bool(item.get("enabled")),
            "status": sm.status_of(key),
            "next_run": nxt.strftime("%Y-%m-%d %H:%M") if nxt else "",
            "last": item.get("last") or {},
        })
    return {"entries": out, "running": sm.running_text()}


def _credential_data() -> Dict[str, Any]:
    # 只回元信息：secret/enable 明文绝不进 bridge JSON（以前 enable 明文回传）
    from infra.credential_store import encryption_status, list_credential_meta
    return {"items": list_credential_meta(),
            "encryption": encryption_status()}


def _parse_kv(text: str) -> Dict[str, str]:
    out = {}
    for part in str(text or "").split(";"):
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def _module_status(name: str):
    """探一个第三方模块到底能不能用。

    这里必须真 import 一次：find_spec 查得到文件却查不出 DLL 加载失败，
    Windows 上 numpy/matplotlib 缺 VC 运行时就是这种"装了但 import 就炸"。
    """
    try:
        import importlib
        mod = importlib.import_module(name)
        ver = str(getattr(mod, "__version__", "") or "")
        if not ver:
            try:
                import importlib.metadata as _md
                ver = _md.version(name)
            except Exception:
                ver = "?"
        return True, ver
    except Exception as exc:  # 含 ImportError / OSError(DLL)
        detail = str(exc).strip() or "导入失败"
        return False, "%s: %s" % (type(exc).__name__, detail[:160])


def _probe_system_ping():
    """真打一包 127.0.0.1，确认系统 ping 在这台机器上叫得动。

    只看命令存在不够：安全软件拦 ICMP、PATH 里是别的 ping，
    都会表现成"任务跑完一行结果都没有"。
    """
    import subprocess
    import sys
    if sys.platform.startswith("win"):
        cmd = ["ping", "-n", "1", "-w", "1500", "127.0.0.1"]
    else:
        cmd = ["ping", "-c", "1", "-W", "2", "127.0.0.1"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=8, creationflags=flags)
    except FileNotFoundError:
        return False, "找不到 ping 命令（PATH 里没有）"
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:160])
    raw = proc.stdout or b""
    text = ""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    got = "TTL=" in text.upper()
    if got:
        return True, "127.0.0.1 有回包"
    first = ""
    for line in text.splitlines():
        if line.strip():
            first = line.strip()[:120]
            break
    return False, "无回包（退出码 %s）%s" % (proc.returncode, ("｜" + first) if first else "")


def _self_check_report() -> str:
    """给界面出的一份体检报告：环境、依赖、文件、能力，一个屏能看完。

    用户那边"点了没结果"时，这张表能直接分出是缺包、缺文件还是环境拦了 ping，
    不用再靠猜。
    """
    import os
    import platform
    import sys

    lines = []
    lines.append("=== 环境 ===")
    bits = 64 if sys.maxsize > 2 ** 32 else 32
    lines.append("Python: %s (%d 位)" % (sys.version.split()[0], bits))
    lines.append("解释器: %s" % sys.executable)
    lines.append("程序目录: %s" % BASE_DIR)
    lines.append("工作目录: %s" % os.getcwd())
    lines.append("系统: %s" % platform.platform())
    try:
        lines.append("标准输出编码: %s" % (getattr(sys.stdout, "encoding", "") or "?"))
        lines.append("文件系统编码: %s" % sys.getfilesystemencoding())
    except Exception:
        pass

    lines.append("")
    lines.append("=== 依赖 ===")
    # 与 README/requirements 口径一致：依赖全部可选、缺失降级（F16）。
    # pandas/openpyxl/matplotlib 缺失影响 CRC 类工具与 Excel 导出，
    # 标“建议”而非“必需”；numpy 是 pandas 的传递依赖，不单独要求；
    # requests 全仓未使用，已移除。
    need = [
        ("pandas", False), ("openpyxl", False), ("matplotlib", False),
        ("netmiko", False), ("paramiko", False), ("pythonping", False),
    ]
    missing = []
    for name, required in need:
        ok, info = _module_status(name)
        mark = "OK" if ok else "未装（可选，相关功能降级）"
        lines.append("%-12s %-4s %s" % (name, mark, info))
        if not ok and required:
            missing.append(name)

    lines.append("")
    lines.append("=== 文件 ===")
    for rel in ("main.py", "core", "infra", "tools"):
        p = BASE_DIR / rel
        lines.append("%-10s %s" % (rel, "OK" if p.exists() else "缺失！"))
    try:
        tool_files = [x.name for x in (BASE_DIR / "tools").glob("*.py") if not x.name.startswith("_")]
        lines.append("工具脚本: %d 个" % len(tool_files))
    except Exception as exc:
        lines.append("工具脚本: 列举失败 %s" % exc)

    lines.append("")
    lines.append("=== 能力 ===")
    ok, info = _probe_system_ping()
    lines.append("系统 ping: %s %s" % ("OK" if ok else "不可用", info))

    try:
        probe_dir = BASE_DIR / "output" / "_ui"
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe = probe_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        lines.append("输出目录可写: OK (%s)" % probe_dir)
    except Exception as exc:
        lines.append("输出目录可写: 失败 %s: %s" % (type(exc).__name__, exc))

    lines.append("")
    lines.append("=== 结论 ===")
    if missing:
        lines.append("缺少依赖：%s" % "、".join(missing))
    lines.append("依赖均为可选：装齐运行依赖执行 "
                 "pip install -r requirements.txt；"
                 "可选增强见 requirements-optional.txt")
    if not ok:
        lines.append("系统 ping 不可用：检查 PATH、安全软件是否拦截 ICMP。")
    if not missing and ok:
        lines.append("环境看起来没问题；若仍无结果，请把这份报告和日志页一起反馈。")
    return "\n".join(lines)


def dispatch(action: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """我统一步调：成功失败都返回 {ok, data}，异常我兜住转成 ok=False，不让 Rust 那边收到崩掉的请求。"""
    try:
        if action == "daily_config_get":
            cfg = _load_daily()
            if "auto_enabled" not in cfg:
                # 老配置没这个键：以流水线定时条目的启用状态为准，
                # 免得 Rust 界面显示未启用、保存时把已有定时关掉
                from core.scheduler import PIPELINE_KEY
                cfg["auto_enabled"] = bool(
                    _scheduler().get(PIPELINE_KEY).get("enabled"))
            return {"ok": True, "data": cfg}

        if action == "daily_config_set":
            cfg = _load_daily()
            changes = _parse_kv(params.get("kv", ""))
            bool_keys = {"skip_collect", "backup_enabled", "auto_enabled"}
            int_keys = {"concurrency", "timeout"}
            for k, v in changes.items():
                if k in bool_keys:
                    cfg[k] = v.lower() in ("1", "true", "yes", "on")
                elif k in int_keys:
                    try:
                        cfg[k] = int(v)
                    except ValueError:
                        pass
                else:
                    cfg[k] = v
            _save_daily(cfg)
            if "auto_enabled" in changes:
                # 同步每日流水线定时条目：以前 Rust 保存只写配置、
                # 不建定时条目，到点永远不会触发（Python 界面保存并
                # 启用时是 set_schedule 的）。没带 auto_enabled 的旧
                # 调用不动已有定时，避免误关。
                from core.scheduler import PIPELINE_KEY
                _scheduler().set_schedule(
                    PIPELINE_KEY,
                    at=cfg.get("daily_time") or "08:30",
                    enabled=bool(cfg.get("auto_enabled")))
            return {"ok": True, "data": cfg}

        if action == "schedule_list":
            return {"ok": True, "data": _schedule_data()}

        if action == "schedule_set":
            sm = _scheduler()
            key = str(params.get("key", ""))
            if not key:
                return {"ok": False, "error": "缺少 key"}
            at = params.get("at") or None
            enabled = params.get("enabled")
            if enabled is not None:
                enabled = str(enabled).lower() in ("1", "true", "yes", "on")
            # F7：Rust 同步当前工具表单参数（params_json），与 Python UI
            # 的 _sync_sched_params 对齐；归一化+校验后才落快照
            sched_params = None
            raw_json = params.get("params_json")
            if raw_json:
                try:
                    parsed = json.loads(raw_json) if isinstance(
                        raw_json, str) else raw_json
                except Exception:
                    return {"ok": False, "error": "params_json 不是合法 JSON"}
                if not isinstance(parsed, dict):
                    return {"ok": False, "error": "params_json 应为对象"}
                from core.registry import Registry
                reg = Registry(BASE_DIR / "tools")
                reg.discover()
                tool = reg.get(key)
                if tool is not None:
                    from core.params import normalize_params
                    sched_params, errors = normalize_params(tool, parsed)
                    if errors:
                        return {"ok": False,
                                "error": "参数有误：%s" % "；".join(errors)}
                else:
                    sched_params = parsed
            item = sm.set_schedule(key, at=at, enabled=enabled,
                                   params=sched_params)
            return {"ok": True, "data": item}

        if action == "schedule_remove":
            sm = _scheduler()
            sm.remove(str(params.get("key", "")))
            return {"ok": True, "data": {}}

        if action == "schedule_run_now":
            # 一次性进程里 run_now 起的是守护线程，本进程随即退出会把
            # 任务一起带走（以前界面报「已开始执行」其实没跑）。
            # 立即运行改走界面常驻的 --scheduler-daemon，这里明确报错
            # 而不是假成功。
            return {"ok": False,
                    "error": "立即运行需经界面常驻调度进程执行，"
                             "请在界面「定时任务总览」里操作"}

        if action == "credential_list":
            return {"ok": True, "data": _credential_data()}

        if action == "credential_set":
            from infra.credential_store import get_credential, set_credential
            name = str(params.get("name", "")).strip()
            if not name:
                return {"ok": False, "error": "凭证名称不能为空"}
            existing = get_credential(name)
            secret = str(params.get("secret", "") or "")
            enable = str(params.get("enable", "") or "")
            clear_enable = str(params.get("clear_enable", "")).lower() in (
                "1", "true", "yes", "on")
            # 编辑已有凭证时 secret/enable 留空 = 保留原值（界面不回显明文，
            # 用户只改用户名时不能把密码清掉）；要清 enable 必须显式 clear_enable
            if existing is not None:
                if not secret:
                    secret = existing.secret
                if clear_enable:
                    enable = ""
                elif not enable:
                    enable = existing.enable
            if not secret:
                return {"ok": False, "error": "新凭证密码不能为空"}
            username = params.get("username")
            if username is None:
                username = existing.username if existing else ""
            auth_type = params.get("auth_type")
            if auth_type is None:
                auth_type = existing.auth_type if existing else "password"
            remark = params.get("remark")
            if remark is None:
                remark = existing.remark if existing else ""
            set_credential(
                name,
                str(username),
                secret,
                enable=enable,
                auth_type=str(auth_type),
                remark=str(remark),
            )
            return {"ok": True, "data": {}}

        if action == "credential_delete":
            from infra.credential_store import delete_credential
            delete_credential(str(params.get("name", "")))
            return {"ok": True, "data": {}}

        if action == "history_list":
            tool_id = str(params.get("tool_id", ""))
            # 与 history_load 同等路径校验：tool_id 只许工具 id 字符集，
            # 防 ../ 穿目录列任意位置（U5）
            import re as _re
            if tool_id and not _re.fullmatch(r"[A-Za-z0-9_-]+", tool_id):
                return {"ok": False, "error": "非法 tool_id"}
            out_base = BASE_DIR / "output"
            items = []
            if tool_id:
                for d in sorted((out_base / tool_id).glob("*"), reverse=True):
                    rp, sp = d / "result.json", d / "summary.json"
                    if not rp.is_file():
                        continue
                    entry = {"dir": d.name, "path": str(d)}
                    if sp.is_file():
                        try:
                            s = json.loads(sp.read_text(encoding="utf-8"))
                            entry.update({
                                "started_at": s.get("started_at", ""),
                                "status": s.get("status", ""),
                                "stats": s.get("stats", {}),
                            })
                        except Exception:
                            pass
                    items.append(entry)
            return {"ok": True, "data": {"items": items[:100],
                                         "total": len(items),
                                         "truncated": len(items) > 100}}

        if action == "history_load":
            # 路径是 Rust 传来的，我卡死只能读 output 下的 result.json，防它穿目录
            rel = str(params.get("dir", ""))
            tool_id = str(params.get("tool_id", ""))
            target = (BASE_DIR / "output" / tool_id / rel / "result.json").resolve()
            allowed = (BASE_DIR / "output").resolve()
            if allowed not in target.parents:
                return {"ok": False, "error": "非法路径"}
            if not target.is_file():
                return {"ok": False, "error": "结果不存在"}
            d = json.loads(target.read_text(encoding="utf-8"))
            cols = list(d.get("columns") or [])
            rows = []
            for it in d.get("items") or []:
                row = it.get("row") or []
                rows.append(["" if v is None else str(v) for v in row])
            summary = {}
            sp = target.parent / "summary.json"
            if sp.is_file():
                try:
                    summary = json.loads(sp.read_text(encoding="utf-8"))
                except Exception:
                    pass
            return {"ok": True, "data": {"columns": cols, "rows": rows, "summary": summary}}

        if action == "param_options":
            # 动态下拉（U5）走这儿：我调工具的 options_provider，
            # crc_trend 的日期、设备那些实时变的选项才保得住
            from core.registry import Registry
            tool_id = str(params.get("tool_id", ""))
            key = str(params.get("key", ""))
            reg = Registry(BASE_DIR / "tools")
            reg.discover()
            tool = reg.get(tool_id)
            if tool is None:
                return {"ok": False, "error": "未找到工具：%s" % tool_id}
            spec = None
            for p in (getattr(tool, "params", None) or []):
                if p.key == key:
                    spec = p
                    break
            if spec is None:
                return {"ok": False, "error": "未找到参数：%s" % key}
            provider = getattr(spec, "options_provider", None)
            if provider:
                # 表单当前值随请求传过来（如 crc_trend 的 history_dir），
                # 日期/设备下拉才能跟随用户选的目录，而不是默认目录
                form_values = {k: v for k, v in params.items()
                               if k not in ("tool_id", "key")}
                try:
                    import inspect
                    takes_arg = len(inspect.signature(provider).parameters) > 0
                except (TypeError, ValueError):
                    takes_arg = False
                raw = provider(form_values) if takes_arg else provider()
            else:
                raw = spec.options or []
            opts = []
            for o in (raw or []):
                if isinstance(o, dict):
                    opts.append({"label": str(o.get("label", "")), "value": str(o.get("value", o.get("label", "")))})
                else:
                    opts.append({"label": str(o), "value": str(o)})
            return {"ok": True, "data": {"options": opts}}

        if action == "device_list_preview":
            # 原 Python 的 form_builder.refresh_device_count：选完清单立即校验回显，
            # Rust 那边选文件按钮要拿这个数填"已加载 N 台"。
            from infra.device_loader import load_devices
            path = str(params.get("path", ""))
            if not path:
                return {"ok": True, "data": {"count": 0, "errors": []}}
            no_cred = str(params.get("no_credential", "")).lower() in ("1", "true", "yes", "on")
            kw = {"default_credential_ref": "default"} if no_cred else {}
            try:
                devices, errs = load_devices(path, **kw)
            except Exception as exc:
                return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
            return {"ok": True, "data": {"count": len(devices), "errors": [str(e) for e in (errs or [])]}}

        if action == "list_output_files":
            # 结果目录文件列表（对齐原 _refresh_result_files）
            tool_id = str(params.get("tool_id", ""))
            rel = str(params.get("dir", ""))
            target = (BASE_DIR / "output" / tool_id / rel).resolve()
            allowed = (BASE_DIR / "output").resolve()
            if allowed != target and allowed not in target.parents:
                return {"ok": False, "error": "非法路径"}
            if not target.is_dir():
                return {"ok": True, "data": {"files": [], "dir": str(target)}}
            exts = {".xlsx", ".csv", ".xls", ".json", ".txt", ".log"}
            files = [p.name for p in sorted(target.iterdir())
                     if p.is_file() and p.suffix.lower() in exts]
            return {"ok": True, "data": {"files": files, "dir": str(target)}}

        if action == "open_output_dir":
            # 用系统文件管理器打开结果目录，原 Python 的 open_output_dir
            import subprocess
            import sys
            rel = str(params.get("dir", ""))
            tool_id = str(params.get("tool_id", ""))
            target = (BASE_DIR / "output" / tool_id / rel).resolve() if rel else (BASE_DIR / "output").resolve()
            allowed = (BASE_DIR / "output").resolve()
            if allowed != target and allowed not in target.parents:
                return {"ok": False, "error": "非法路径"}
            target.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", str(target)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True, "data": {"dir": str(target)}}

        if action == "tool_list_files":
            # 参数区右侧那个「历史结果」列表（原版 _refresh_result_files）：
            # 目录取的是工具自己声明的 result_files_param 参数值，不是 output 下面瞎猜。
            from core.registry import Registry
            tool_id = str(params.get("tool_id", ""))
            folder = str(params.get("folder", ""))
            reg = Registry(BASE_DIR / "tools")
            reg.discover()
            tool = reg.get(tool_id)
            if tool is None:
                return {"ok": False, "error": "未找到工具：%s" % tool_id}
            if not folder:
                return {"ok": True, "data": {"files": []}}
            try:
                files = tool.list_result_files(folder) or []
            except Exception as exc:
                return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
            return {"ok": True, "data": {"files": [{"name": n, "path": p} for n, p in files]}}

        if action == "tool_load_file":
            # 双击历史结果读进结果表（原版 _open_selected_result → load_result_file）
            from core.registry import Registry
            tool_id = str(params.get("tool_id", ""))
            path = str(params.get("path", ""))
            reg = Registry(BASE_DIR / "tools")
            reg.discover()
            tool = reg.get(tool_id)
            if tool is None:
                return {"ok": False, "error": "未找到工具：%s" % tool_id}
            try:
                loaded = tool.load_result_file(path)
            except Exception as exc:
                return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
            if not loaded:
                return {"ok": False, "error": "这个工具不支持载入历史结果"}
            cols, rows = loaded
            return {"ok": True, "data": {
                "columns": list(cols or []),
                "rows": [["" if v is None else str(v) for v in r] for r in (rows or [])],
            }}

        if action == "open_path":
            # 打开用户在参数里自己填的结果目录（原版「打开目录」按钮就干这个）。
            # 只开目录、只走系统文件管理器，不拼 shell，路径是用户自己填的。
            import subprocess
            import sys
            folder = str(params.get("folder", ""))
            if not folder:
                return {"ok": False, "error": "目录为空"}
            target = Path(folder).expanduser()
            if not target.is_dir():
                return {"ok": False, "error": "目录不存在：%s" % target}
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", str(target)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True, "data": {"dir": str(target)}}

        if action == "export_result":
            from core.result_writer import export_rows
            path = str(params.get("path", ""))
            if not path:
                return {"ok": False, "error": "缺少导出路径"}
            cols_raw = str(params.get("columns", ""))
            cols = [c for c in cols_raw.split("|") if c]
            try:
                rows = json.loads(str(params.get("rows", "[]")))
            except Exception:
                rows = []
            saved = export_rows(rows, cols, path)
            return {"ok": True, "data": {"path": str(saved)}}

        if action == "self_check":
            return {"ok": True, "data": {"text": _self_check_report()}}

        return {"ok": False, "error": "未知 action：%s" % action}
    except Exception as exc:
        logger.exception("bridge action 失败：%s", action)
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
