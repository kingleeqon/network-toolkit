# -*- coding: utf-8 -*-
"""我写这个文件，是把 chart 消息里的 Figure / raw 变成能跨进程传的结构化数据。

Figure 过不了进程边界，但我没去改任何工具和原来的 tkinter 界面，
它们照样生成 Figure 给主线程画。我只是在 bridge 序列化那一步，
给 chart 消息多塞一个 chartdata 字段（纯 JSON），Rust 拿去用 egui_plot 重画，
Figure/render 那些没法序列化的就丢掉不管。
还是那条规矩：兼容 Python 3.8，别用 PEP604 和新版内建泛型。
"""
from typing import Any, Dict, List, Optional


def _hover_to_data(fig: Any, title: str) -> Optional[Dict[str, Any]]:
    """crc_trend 画图时把数据藏在 Figure 的 _ntk_hover 里，我从那儿把它掏出来。"""
    hover = getattr(fig, "_ntk_hover", None)
    if not hover:
        return None
    items = list(hover.get("items") or [])
    if not items:
        return None
    horizontal = bool(hover.get("horizontal", False))
    labels = [str(it.get("label") or it.get("title", "")) for it in items]
    values = [_num(it.get("value")) for it in items]
    notes = [str(it.get("sub", "")) for it in items]
    # horizontal 为真就是横向排行条，为假是纵向的每日 diff 柱，累计值塞在 sub 里
    if horizontal:
        # matplotlib 横向条形图是下→上排的，items 顺序是名次的逆序；
        # Rust 从上往下渲染，直接逆序恢复名次（按值重排会让等值项乱序）
        order = list(reversed(range(len(values))))
        return {
            "kind": "bar", "title": title, "horizontal": True,
            "value_label": str(hover.get("value_label", "")),
            "log_axis": bool(hover.get("log_axis", False)),
            "labels": [labels[i] for i in order],
            "values": [values[i] for i in order],
            "notes": [notes[i] for i in order],
        }
    # 纵向图里 sub 写着「区间累计增量 xxx」，我试着把它抠出来当第二条线
    today = [_parse_sub_number(n) for n in notes]
    data: Dict[str, Any] = {
        "kind": "bar", "title": title, "horizontal": False,
        "value_label": str(hover.get("value_label", "")),
        "labels": labels, "values": values, "notes": notes,
    }
    if any(v is not None for v in today):
        data["secondary"] = [v if v is not None else 0 for v in today]
        data["secondary_label"] = "区间累计增量"
    return data


def _num(v: Any) -> float:
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return 0.0


def _parse_sub_number(sub: str) -> Optional[float]:
    """sub 里那种「累计 12345」「SW-01 连续 3 天」的文字，我把数字抠出来，抠不到就返回 None。"""
    import re
    m = re.search(r"(-?[\d,]+(?:\.\d+)?)", str(sub).replace(",", ""))
    return _num(m.group(1)) if m else None


def _raw_to_data(raw: Any, title: str, key: str) -> Optional[Dict[str, Any]]:
    """ping_check 传过来的 raw 本来就是纯数据，我按 key 认出是哪种图再转成结构。"""
    if raw is None:
        return None
    # 延迟走势：{"series":[(label,[(seq,rtt),...]),...], "no_reply":[...]}，老版本直接是 list
    if key == "ping_latency" or (isinstance(raw, dict) and "series" in raw):
        series_in = raw.get("series", []) if isinstance(raw, dict) else list(raw)
        no_reply = list(raw.get("no_reply", [])) if isinstance(raw, dict) else []
        series = []
        for item in series_in:
            try:
                label, pts = item
            except (TypeError, ValueError):
                continue
            # 序号/延迟非负：负值是解析异常，钳 0 再给 Rust 画，
            # 否则 egui 自动定界会把负刻度画出来
            points = [[max(0, _num(p[0])), max(0, _num(p[1]))]
                      for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            series.append({"label": str(label), "points": points})
        return {"kind": "line", "title": title, "series": series,
                "x_label": "序号", "y_label": "RTT(ms)", "no_reply": [str(x) for x in no_reply]}
    # 丢包率就是一串 (label, 百分比)，我按百分比从高到低排
    if key == "ping_loss" or (isinstance(raw, list) and raw and isinstance(raw[0], (list, tuple)) and len(raw[0]) == 2):
        pairs = [(str(a), min(100, max(0, _num(b)))) for a, b in raw]
        pairs.sort(key=lambda kv: -kv[1])
        return {"kind": "bar", "title": title, "horizontal": True,
                "value_label": "丢包率(%)",
                "labels": [p[0] for p in pairs], "values": [p[1] for p in pairs],
                "notes": [""] * len(pairs)}
    # 详情这张是 PingResult 对象，我直接从它的 series 里取点
    series_attr = getattr(raw, "series", None)
    if series_attr is not None:
        points = [[max(0, _num(p[0])), max(0, _num(p[1]))]
                  for p in series_attr if isinstance(p, (list, tuple)) and len(p) >= 2]
        target = getattr(raw, "target", None)
        label = str(getattr(raw, "label", "")
                    or getattr(target, "label", "")
                    or getattr(raw, "ip", ""))
        return {"kind": "line", "title": title,
                "series": [{"label": label, "points": points}],
                "x_label": "序号", "y_label": "RTT(ms)"}
    return None



def _subtitle_for(data, fig):
    """仪表盘风副标题：图自带 heading 优先，Ping 图按数据现算关键指标。"""
    heading = getattr(fig, "_ntk_heading", None) if fig is not None else None
    if heading and len(heading) > 1 and heading[1]:
        return str(heading[1])
    try:
        if data.get("kind") == "line" and "RTT" in str(data.get("y_label", "")):
            series = data.get("series") or []
            ys = [pt[1] for s_ in series for pt in s_.get("points", [])]
            sub = "%d 个目标" % len(series)
            if ys:
                sub += " · 最高延迟 %.1fms" % max(ys)
            if data.get("no_reply"):
                sub += " · %d 个目标无回包" % len(data["no_reply"])
            return sub
        if "丢包率" in str(data.get("value_label", "")) and data.get("values"):
            return "%d 个目标 · 最高 %s %g%%" % (
                len(data["values"]), data["labels"][0], data["values"][0])
    except Exception:
        pass
    return ""


def to_chartdata(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """这是我的总入口：从 chart 消息的 payload 里做出 chartdata，做不出来就返回 None，不耽误原来的消息流。"""
    if not isinstance(payload, dict):
        return None
    title = str(payload.get("title", ""))
    key = str(payload.get("key", ""))
    # ping_check 的 Figure 是张实时空图，数据全在 raw 里，我优先认它
    raw = payload.get("raw")
    if raw is not None:
        try:
            data = _raw_to_data(raw, title, key)
            if data:
                data["key"] = key
                data["subtitle"] = _subtitle_for(data, payload.get("figure"))
                return data
        except Exception:
            pass
    fig = payload.get("figure")
    if fig is not None:
        # 多接口对比图直接挂了结构化数据（_ntk_chart），优先用它；
        # 以前没挂，Rust 版这张图直接消失
        direct = getattr(fig, "_ntk_chart", None)
        if isinstance(direct, dict) and direct.get("series"):
            data = dict(direct)
            data.setdefault("title", title)
            data["key"] = key
            data["subtitle"] = _subtitle_for(data, fig)
            return data
    # crc_trend 的数据在 Figure 的 _ntk_hover 里，去那儿找
    if fig is not None:
        try:
            data = _hover_to_data(fig, title)
            if data:
                data["key"] = key
                data["subtitle"] = _subtitle_for(data, payload.get("figure"))
                return data
        except Exception:
            pass
        # 像「历史数据不足」「暂无数据」这种提示卡没有 hover 数据，
        # 我就把 ax.texts 里的文字捞出来做个 notice，免得 Rust 那边显示「未知图表类型」
        try:
            data = _notice_to_data(fig, title)
            if data:
                data["key"] = key
                data["subtitle"] = _subtitle_for(data, payload.get("figure"))
                return data
        except Exception:
            pass
    return None


def _notice_to_data(fig: Any, title: str) -> Optional[Dict[str, Any]]:
    """那种关了坐标轴的纯文字提示卡，我把上面的字读出来做成 notice 数据。"""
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
