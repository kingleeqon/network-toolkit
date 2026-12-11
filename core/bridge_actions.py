# -*- coding: utf-8 -*-
"""管理类桥接命令（供 Rust UI 主动请求）：定时配置/总览、凭证管理。

- 加密、调度、写盘逻辑全部复用 Python 既有模块，Rust 只做界面。
- 每个 action 输出一条 `__action_result__` JSON + 由 main 补 control 终态。
- 敏感值（凭证密码）绝不回传明文：credential_get 只给用户名等元信息。
Python 3.8 兼容。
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
    """定时总览：每个条目的时间/启用/状态/下次时间/上次结果。"""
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
    """返回 {ok: bool, data: ...}；不抛异常（异常转成 ok=False + error）。"""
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
            # 只允许读 output 目录下的 result.json，防目录穿越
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
            # 动态下拉选项（U5）：调用工具的 options_provider，保住 crc_trend 日期/设备等动态项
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
