# -*- coding: utf-8 -*-
"""图表数据化：把 chart 消息里的 Figure / raw 转成可跨进程传输的结构化数据。

- 不改动任何工具，也不改动原 tkinter UI：Figure 仍照常生成给主线程渲染。
- 仅在 bridge 序列化时，为 chart 消息附加 `chartdata` 字段（纯 JSON 结构）。
- Rust 端消费 chartdata 用 egui_plot 重绘，忽略不可序列化的 Figure/render。

Python 3.8 兼容：不用 PEP604 联合类型与内建泛型。
"""
from typing import Any, Dict, List, Optional


def _hover_to_data(fig: Any, title: str) -> Optional[Dict[str, Any]]:
    """从 matplotlib Figure 的 `_ntk_hover` 提取结构化数据（crc_trend 的柱/走势图）。"""
    hover = getattr(fig, "_ntk_hover", None)
    if not hover:
        return None
    items = list(hover.get("items") or [])
    if not items:
        return None
    horizontal = bool(hover.get("horizontal", False))
    labels = [str(it.get("title", "")) for it in items]
    values = [_num(it.get("value")) for it in items]
    notes = [str(it.get("sub", "")) for it in items]
    # horizontal=True → 横向条形图（排行）；False → 纵向（每日 diff 柱 + 累计在 sub）
    if horizontal:
        return {
            "kind": "bar", "title": title, "horizontal": True,
            "value_label": str(hover.get("value_label", "")),
            "labels": labels, "values": values, "notes": notes,
        }
    # 纵向：把 sub 里的「累计 xxx」尝试解析为第二条线
    today = [_parse_sub_number(n) for n in notes]
    data: Dict[str, Any] = {
        "kind": "bar", "title": title, "horizontal": False,
        "value_label": str(hover.get("value_label", "")),
        "labels": labels, "values": values, "notes": notes,
    }
    if any(v is not None for v in today):
        data["secondary"] = [v if v is not None else 0 for v in today]
        data["secondary_label"] = "累计"
    return data


def _num(v: Any) -> float:
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return 0.0


def _parse_sub_number(sub: str) -> Optional[float]:
    """从 '累计 12345' / 'SW-01\n连续 3 天' 之类文本里抽出数值，抽不到返回 None。"""
    import re
    m = re.search(r"(-?[\d,]+(?:\.\d+)?)", str(sub).replace(",", ""))
    return _num(m.group(1)) if m else None


def _raw_to_data(raw: Any, title: str, key: str) -> Optional[Dict[str, Any]]:
    """把 ping_check 的 raw 纯数据转成结构化数据。"""
    if raw is None:
        return None
    # 延迟走势：{"series":[(label,[(seq,rtt),...]),...], "no_reply":[...]} 或旧格式 list
    if key == "ping_latency" or (isinstance(raw, dict) and "series" in raw):
        series_in = raw.get("series", []) if isinstance(raw, dict) else list(raw)
        no_reply = list(raw.get("no_reply", [])) if isinstance(raw, dict) else []
        series = []
        for item in series_in:
            try:
                label, pts = item
            except (TypeError, ValueError):
                continue
            points = [[_num(p[0]), _num(p[1])] for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            series.append({"label": str(label), "points": points})
        return {"kind": "line", "title": title, "series": series,
                "x_label": "序号", "y_label": "RTT(ms)", "no_reply": [str(x) for x in no_reply]}
    # 丢包率：[(label, loss_pct), ...]
    if key == "ping_loss" or (isinstance(raw, list) and raw and isinstance(raw[0], (list, tuple)) and len(raw[0]) == 2):
        pairs = [(str(a), _num(b)) for a, b in raw]
        pairs.sort(key=lambda kv: -kv[1])
        return {"kind": "bar", "title": title, "horizontal": True,
                "value_label": "丢包率(%)",
                "labels": [p[0] for p in pairs], "values": [p[1] for p in pairs],
                "notes": [""] * len(pairs)}
    # 详情：PingResult 对象，取 series
    series_attr = getattr(raw, "series", None)
    if series_attr is not None:
        points = [[_num(p[0]), _num(p[1])] for p in series_attr if isinstance(p, (list, tuple)) and len(p) >= 2]
        label = str(getattr(raw, "label", "") or getattr(raw, "ip", ""))
        return {"kind": "line", "title": title,
                "series": [{"label": label, "points": points}],
                "x_label": "序号", "y_label": "RTT(ms)"}
    return None


def to_chartdata(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """入口：从 chart 消息的 payload 生成 chartdata；失败返回 None（不影响原消息流）。"""
    if not isinstance(payload, dict):
        return None
    title = str(payload.get("title", ""))
    key = str(payload.get("key", ""))
    # ping_check：raw 已是纯数据，优先用它（Figure 是实时空图）
    raw = payload.get("raw")
    if raw is not None:
        try:
            data = _raw_to_data(raw, title, key)
            if data:
                data["key"] = key
                return data
        except Exception:
            pass
    # crc_trend：从 Figure 的 _ntk_hover 提取
    fig = payload.get("figure")
    if fig is not None:
        try:
            data = _hover_to_data(fig, title)
            if data:
                data["key"] = key
                return data
        except Exception:
            pass
        # 无 hover 数据的提示卡（如「历史数据不足」「暂无数据」）：
        # 提取 ax.texts 的文字，产出 notice 型数据，避免 Rust 侧显示「未知图表类型」
        try:
            data = _notice_to_data(fig, title)
            if data:
                data["key"] = key
                return data
        except Exception:
            pass
    return None


def _notice_to_data(fig: Any, title: str) -> Optional[Dict[str, Any]]:
    """把纯文字 Figure（axis off 的提示卡）转成 notice 型数据。"""
    axes = getattr(fig, "axes", None) or []
    texts: List[str] = []
    for ax in axes:
        for t in (getattr(ax, "texts", None) or []):
            s = str(getattr(t, "get_text", lambda: "")())
            if s.strip():
                texts.append(s.strip())
    if not texts:
        return None
    return {"kind": "notice", "title": title, "lines": texts}
