# -*- coding: utf-8 -*-
"""SecureCRT 会话 .ini 文件的读写公共工具（收敛自多个会话管理脚本）。

统一处理编码自适应、字段提取、批量修改。所有写操作默认先备份。

止血批约定（第一批修复）：
- 读入时记录原编码，写回时用原编码 + 原行尾，不再一律转 UTF-8；
- 字段不存在时绝不追加到文件末尾（SecureCRT ini 是分节结构，追加大概率
  不在目标节内，等于没生效还污染文件），而是如实报为「缺失」；
- 写文件走临时文件 + os.replace 原子替换，编码失败/写一半崩溃都不会
  把原文件写坏。
"""
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# 多脚本尝试的编码顺序（latin-1 兜底，任何字节都能解）
_ENCODINGS = ("utf-8", "gbk", "gb2312", "latin-1")

# 字段名 -> ini 键名。读端（提取）与写端（替换）共用这一张表，
# 避免出现「写端准备好了、读端没补」导致字段静默同步不到的问题。
_FIELD_KEYS = {
    "username": 'S:"Username"',
    "hostname": 'S:"Hostname"',
    "password": 'S:"Password V2"',
    "login_script": 'S:"Login Script V3"',
    "session_password_saved": 'D:"Session Password Saved"',
    "pre_connect": 'S:"Local Shell Command Pre-connect V2"',
    "emulation": 'S:"Emulation"',
    "initial_cr": 'D:"Send Initial Carriage Return"',
    # 会话台账常用字段（session_extract 提取用；键名为 SecureCRT 通用写法，
    # 端口键名随协议不同，extract_port 另有兜底扫描）
    "protocol": 'S:"Protocol Name"',
    "port": 'D:"[SSH2] Port"',
}


def _field_pattern(field):
    key = _FIELD_KEYS.get(field)
    if not key:
        return None
    # 行首锚定（允许前导空白），值取到行尾；\r 由 strip 处理
    return re.compile(r"(?m)^[ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*(.*?)[ \t]*\r?$")


# SecureCRT 会话 ini 常见字段（键名 -> 提取正则），由 _FIELD_KEYS 生成，保证读写一致
_FIELD_PATTERNS = {name: _field_pattern(name) for name in _FIELD_KEYS}


def read_ini_with_encoding(path, encodings=_ENCODINGS):
    """读 ini 文本，返回 (content, encoding)；读不了返回 (None, None)。

    encoding 是实际命中的编码，写回时必须用它，否则 GBK 文件会被
    转成 UTF-8，SecureCRT 再读就可能乱码。带 BOM 的 UTF-8 识别为
    utf-8-sig，写回时 BOM 还在。
    """
    try:
        raw = Path(path).read_bytes()
    except Exception:
        return None, None
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            pass
    for enc in encodings:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return None, None


def read_ini(path, encodings=_ENCODINGS):
    """按多种编码读文本，全部失败返回 None。"""
    content, _enc = read_ini_with_encoding(path, encodings)
    return content


def extract_field(content, field):
    """从 ini 文本提取字段值，未找到返回 None。"""
    pattern = _FIELD_PATTERNS.get(field)
    if pattern is None:
        return None
    m = pattern.search(content or "")
    return m.group(1).strip() if m else None


# 端口键名随协议变化：[SSH2] Port / [Telnet] Port / Port 等，兜底扫描
_PORT_PATTERN = re.compile(
    r'(?m)^[ \t]*D:"(?:\[[^\]]+\]\s*)?Port"[ \t]*=[ \t]*0*(\d+)[ \t]*\r?$')


def extract_port(content):
    """提取会话端口（十进制字符串），未找到返回 None。

    SecureCRT 的 D: 型整数常写成 8 位十六进制（如 00000016=22），
    这里按其惯例：8 位且含 a-f 或以 0000 开头按十六进制解析，
    其余按十进制。拿不准时原样返回，避免把端口改错。
    """
    m = _PORT_PATTERN.search(content or "")
    if not m:
        return None
    raw = m.group(0).rsplit("=", 1)[-1].strip()
    try:
        if len(raw) == 8 and (raw.startswith("0000")
                              or any(c in raw.lower() for c in "abcdef")):
            return str(int(raw, 16))
        return str(int(raw, 10))
    except ValueError:
        return raw


def iter_ini_files(directory, recursive=True):
    """遍历目录下所有 .ini 文件（扩展名大小写不敏感），返回排序后的 Path 列表。

    跳过 _backup 目录：那是本工具自己写的备份，再扫进来会把备份当会话
    重复处理/重复导出。
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    candidates = directory.rglob("*") if recursive else directory.glob("*")
    out = []
    for p in candidates:
        if not p.is_file() or p.suffix.lower() != ".ini":
            continue
        try:
            rel_parts = p.relative_to(directory).parts
        except ValueError:
            rel_parts = p.parts
        if "_backup" in rel_parts[:-1]:
            continue
        out.append(p)
    out.sort(key=lambda p: str(p).lower())
    return out


def backup_ini(path, backup_root=None):
    """复制 ini 到备份目录，返回备份路径；失败返回 None。

    调用方必须检查返回值：备份失败就不能继续覆盖原文件。
    同一秒内重复备份同一文件时加序号，不覆盖上一份备份。
    """
    path = Path(path)
    backup_root = Path(backup_root) if backup_root else path.parent / "_backup"
    try:
        backup_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = backup_root / ("%s.%s.bak" % (path.name, stamp))
        counter = 1
        while dest.exists():
            counter += 1
            dest = backup_root / ("%s.%s-%d.bak" % (path.name, stamp, counter))
        shutil.copy2(str(path), str(dest))
        return dest
    except Exception:
        return None


def replace_fields_detailed(content, replacements):
    """按字段名批量替换值，返回 (new_content, changed_fields, missing_fields)。

    - 只替换已存在的字段行，保留该行原有行尾（CRLF 文件不会被改成混合行尾）；
    - 字段不存在记入 missing_fields，绝不追加到文件末尾冒充成功；
    - value 为 None 的字段跳过（不算 changed 也不算 missing）。
    """
    changed = []
    missing = []
    new_content = content or ""
    for field, value in (replacements or {}).items():
        if value is None:
            continue
        if "\n" in str(value) or "\r" in str(value):
            raise ValueError("字段 %s 的值含换行，拒绝写入 ini" % field)
        key = _FIELD_KEYS.get(field)
        if not key:
            missing.append(field)
            continue
        # 匹配整行（不含行尾），替换时把原行尾原样接回去
        pattern = re.compile(
            r"(?m)^([ \t]*)" + re.escape(key) + r"[ \t]*=.*?(?=\r\n|\n|\r|$)")
        replacement = "%s=%s" % (key, value)

        def _sub(m, _replacement=replacement):
            return m.group(1) + _replacement

        new_content, n = pattern.subn(_sub, new_content, count=1)
        if n:
            changed.append(field)
        else:
            missing.append(field)
    return new_content, changed, missing


def replace_fields(content, replacements):
    """按字段名批量替换值。replacements: {field: value}。

    返回 (new_content, changed_fields)。字段不存在时不追加、不算 changed；
    需要知道哪些字段缺失的调用方请用 replace_fields_detailed。
    """
    new_content, changed, _missing = replace_fields_detailed(content, replacements)
    return new_content, changed


def write_ini_atomic(path, content, encoding):
    """用原编码把 content 原子写回 path。

    先在内存里编码（编不了直接抛错，原文件分毫不动），再写同目录临时
    文件、flush 后 os.replace 换名。写一半崩溃/断电，原文件仍是旧内容。
    """
    path = Path(path)
    data = content.encode(encoding or "utf-8")  # 编码失败在此抛错，未触碰原文件
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        try:
            shutil.copymode(str(path), tmp_name)
        except Exception:
            pass
        os.replace(tmp_name, str(path))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _field_key(field):
    """字段名 -> ini 键名（如 username -> S:"Username"）。未知字段返回原样。"""
    return _FIELD_KEYS.get(field, field)
