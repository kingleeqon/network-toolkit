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

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent


def _daily_config_path() -> Path:
    return BASE_DIR / "scripts" / "daily_config.json"


def _load_daily() -> Dict[str, Any]:
    p = _daily_config_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_daily(cfg: Dict[str, Any]) -> None:
    _daily_config_path().write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
    from infra.credential_store import get_credential, list_credentials
    items = []
    for name in list_credentials():
        c = get_credential(name) or None
        items.append({
            "name": name,
            "username": getattr(c, "username", "") if c else "",
            "enable": getattr(c, "enable", "") if c else "",
            "auth_type": getattr(c, "auth_type", "password") if c else "password",
            "has_secret": bool(c and getattr(c, "secret", "")),
        })
    return {"items": items}


def _parse_kv(text: str) -> Dict[str, str]:
    out = {}
    for part in str(text or "").split(";"):
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def dispatch(action: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """我统一步调：成功失败都返回 {ok, data}，异常我兜住转成 ok=False，不让 Rust 那边收到崩掉的请求。"""
    try:
        if action == "daily_config_get":
            return {"ok": True, "data": _load_daily()}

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
            item = sm.set_schedule(key, at=at, enabled=enabled)
            return {"ok": True, "data": item}

        if action == "schedule_remove":
            sm = _scheduler()
            sm.remove(str(params.get("key", "")))
            return {"ok": True, "data": {}}

        if action == "schedule_run_now":
            sm = _scheduler()
            ok, msg = sm.run_now(str(params.get("key", "")))
            return {"ok": bool(ok), "data": {"message": msg}}

        if action == "credential_list":
            return {"ok": True, "data": _credential_data()}

        if action == "credential_set":
            from infra.credential_store import set_credential
            set_credential(
                str(params.get("name", "")),
                str(params.get("username", "")),
                str(params.get("secret", "")),
                enable=str(params.get("enable", "")),
                auth_type=str(params.get("auth_type", "password")),
                remark=str(params.get("remark", "")),
            )
            return {"ok": True, "data": {}}

        if action == "credential_delete":
            from infra.credential_store import delete_credential
            delete_credential(str(params.get("name", "")))
            return {"ok": True, "data": {}}

        if action == "history_list":
            tool_id = str(params.get("tool_id", ""))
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
            return {"ok": True, "data": {"items": items[:100]}}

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
            raw = provider() if provider else (spec.options or [])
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

        return {"ok": False, "error": "未知 action：%s" % action}
    except Exception as exc:
        logger.exception("bridge action 失败：%s", action)
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
