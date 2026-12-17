# -*- coding: utf-8 -*-
"""参数归一化统一入口（F8）。

CLI / bridge(stdin JSON) / 调度器快照 / Rust 表单四条入口以前各猜各的：
CLI 把任何 "true"/纯数字字符串猜成 bool/int（文本参数 "123"、路径 "true"
被悄悄改类型），负数小数又不转；默认值不填、必填/范围/选项不校验，
错误拖到工具深处才爆。现在统一按工具声明的 ParamSpec 归一化：

- 只转换声明类型的参数；text/password/file/dir/device_list 原样保留字符串
- int 接受 int/整数字符串/整数浮点，校验 min/max
- bool 接受 bool 与 true/false/1/0/yes/no/on/off（大小写不敏感）
- choice 校验 options（有动态 options_provider 时不硬拦，选项随运行时变）
- 缺失参数填 default；必填为空报错（enabled_when 不满足时跳过必填）
- 未知参数保留原样透传（工具可能读声明外参数，不擅自丢弃）
- 最后调用 tool.validate_params 做跨字段校验

返回 (params, errors)：errors 非空时调用方应拒绝启动并把错误给用户。
"""
from core.errors import ConfigError

_TRUE = {"true", "1", "yes", "on", "y"}
_FALSE = {"false", "0", "no", "off", "n", ""}


def _is_empty(value):
    return value is None or (isinstance(value, str) and value.strip() == "")


def _enabled(spec, values):
    cond = getattr(spec, "enabled_when", None)
    if not cond:
        return True
    for key, allowed in cond.items():
        cur = values.get(key)
        if str(cur) not in [str(a) for a in (allowed or [])]:
            return False
    return True


def _convert(spec, value, errors):
    kind = spec.type
    label = spec.label or spec.key
    if kind == "int":
        if isinstance(value, bool):
            errors.append("参数「%s」应为整数" % label)
            return value
        try:
            if isinstance(value, float):
                if value != int(value):
                    raise ValueError
                num = int(value)
            else:
                num = int(str(value).strip(), 10)
        except (TypeError, ValueError):
            errors.append("参数「%s」应为整数，收到：%r" % (label, value))
            return value
        if spec.min is not None and num < spec.min:
            errors.append("参数「%s」不能小于 %s（收到 %d）" % (label, spec.min, num))
        if spec.max is not None and num > spec.max:
            errors.append("参数「%s」不能大于 %s（收到 %d）" % (label, spec.max, num))
        return num
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        errors.append("参数「%s」应为布尔值，收到：%r" % (label, value))
        return value
    if kind == "choice":
        text = "" if value is None else str(value)
        options = spec.options or []
        if options and spec.options_provider is None:
            allowed = [str(o.get("value", "")) for o in options
                       if isinstance(o, dict)]
            if allowed and text not in allowed:
                errors.append("参数「%s」取值不在可选范围内：%r" % (label, text))
        return text
    # text/password/file/dir/device_list：字符串原样，不猜类型
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def normalize_params(tool, raw):
    """按 tool.params 归一化 raw(dict) → (params, errors[list[str]])。"""
    raw = dict(raw or {})
    specs = list(getattr(tool, "params", []) or [])
    known = {s.key for s in specs}
    params = {k: v for k, v in raw.items() if k not in known}
    errors = []
    # 先填默认值/原值，供 enabled_when 判断
    staged = {}
    for spec in specs:
        if spec.key in raw and not _is_empty(raw[spec.key]):
            staged[spec.key] = raw[spec.key]
        elif spec.key in raw and spec.type in ("text", "password", "file",
                                               "dir", "device_list", "choice"):
            staged[spec.key] = raw[spec.key]  # 显式清空要保留，不回填默认
        elif spec.default is not None:
            staged[spec.key] = spec.default
        elif spec.key in raw:
            staged[spec.key] = raw[spec.key]
    for spec in specs:
        if spec.key not in staged:
            if spec.required and _enabled(spec, staged):
                errors.append("参数「%s」为必填" % (spec.label or spec.key))
            continue
        value = staged[spec.key]
        if _is_empty(value):
            if spec.required and _enabled(spec, staged):
                errors.append("参数「%s」为必填" % (spec.label or spec.key))
            params[spec.key] = "" if spec.type != "bool" else False
            continue
        params[spec.key] = _convert(spec, value, errors)
    if not errors:
        try:
            err = tool.validate_params(params)
        except Exception as exc:  # 校验本身崩了也要当参数错误报
            err = "参数校验失败：%s" % exc
        if err:
            errors.append(str(err))
    return params, errors


def normalize_or_raise(tool, raw):
    params, errors = normalize_params(tool, raw)
    if errors:
        raise ConfigError("参数有误：%s" % "；".join(errors))
    return params
