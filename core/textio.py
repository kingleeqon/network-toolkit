# -*- coding: utf-8 -*-
"""文本编码与原子落盘的统一入口（Windows 兼容专项）。

目标环境是 Windows + Python 3.8：控制台/管道默认代码页通常是 GBK(cp936)，
locale.getpreferredencoding() 随机器而变。凡是跨进程、落盘、读外部文件的
文本，都不许靠默认编码猜，统一走这里：

- 程序自己写的文件：一律 UTF-8（给 Excel 直接打开的 CSV 用 utf-8-sig 带 BOM，
  否则中文版 Excel 按 GBK 打开必乱码；设备归档 .log/.cfg 不带 BOM，
  首行厂商标识不能被 BOM 污染，解析器按 UTF-8/GBK 自适应读）。
- 读外部文件（配置/清单/设备回显/SecureCRT ini）：UTF-8(含 BOM) → GB18030
  自适应。GB18030 是 GBK 超集，现场 GBK 文件可无损读；最后 latin-1 兜底
  只保证不崩，内容可能已损坏，调用方能校验的应校验。
- 原子写：同目录临时文件 + os.replace。Windows 上目标文件被 Excel/记事本
  占用时 replace 抛 PermissionError(WinError 5/32)，短暂重试几次再放弃，
  且失败时原文件保持完整（不留半截文件被后续对比当有效数据）。
"""
import json
import os
import tempfile
import time
from pathlib import Path

# 外部文本的解码顺序。utf-8-sig 先行：带 BOM 的 UTF-8 若按 utf-8 解，
# BOM 会变成文件首字符 \ufeff，污染表头/首行标识。
_DECODE_ORDER = ("utf-8-sig", "utf-8", "gb18030")


def decode_bytes(data):
    """bytes → str：UTF-8(BOM) → UTF-8 → GB18030 → latin-1 兜底。"""
    if isinstance(data, str):
        return data
    raw = bytes(data or b"")
    for enc in _DECODE_ORDER:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def read_text_adaptive(path):
    """读外部文本文件并自适应解码（GBK 配置/清单/回显不乱码）。"""
    return decode_bytes(Path(path).read_bytes())


def load_json_adaptive(path):
    """读 JSON 配置：容忍用户用记事本以 GBK/ANSI 保存的配置文件。

    Windows 记事本旧版本默认 ANSI(GBK) 保存，用户手改 schedules.json /
    daily_config.json 后程序按 UTF-8 读会直接报错、配置静默失效。
    """
    return json.loads(read_text_adaptive(path))


def atomic_write_bytes(path, data, retries=5):
    """原子写 bytes：临时文件写完 fsync 后 os.replace 到目标。

    Windows 文件占用（Excel 打开着 result.csv、记事本开着配置）时
    replace 抛 PermissionError；重试 retries 次（间隔递增）仍失败则抛错，
    原文件不被破坏，临时文件清理掉。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp",
                                    dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        last_exc = None
        for attempt in range(max(1, retries)):
            try:
                os.replace(tmp_name, str(target))
                return target
            except PermissionError as exc:  # WinError 5/32：目标被占用
                last_exc = exc
                time.sleep(0.1 * (attempt + 1))
        raise last_exc
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def atomic_write_text(path, text, encoding="utf-8", newline=None, retries=5):
    """原子写文本。newline='\\r\\n' 时先把行尾统一再翻译，避免 \\r\\r\\n。"""
    content = text or ""
    if newline:
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        if newline != "\n":
            content = content.replace("\n", newline)
    return atomic_write_bytes(path, content.encode(encoding), retries=retries)


def escape_spreadsheet_cell(value):
    """防 Excel 公式注入：字符串以 = + - @（或 tab/CR 后接这些）开头时前缀单引号。

    设备名/接口描述来自设备回显与清单，属不可信文本；原样进 xlsx/csv，
    Excel 打开会把 =cmd|... 之类当公式执行。数字类型原样保留，
    字符串形式的负数会被转义（报表里显示 '-5，可接受的安全代价）。
    """
    if not isinstance(value, str):
        return value
    stripped = value.lstrip("\t\r\n ")
    if stripped[:1] in ("=", "+", "-", "@", "|", "%"):
        return "'" + value
    return value


def escape_spreadsheet_row(row):
    return [escape_spreadsheet_cell(v) for v in row]
