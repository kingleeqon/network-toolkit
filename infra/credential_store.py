# -*- coding: utf-8 -*-
"""凭证库（对应 PRD FR-121 / 15.6.5）。

加密优先 Windows DPAPI（pywin32），降级 Fernet（cryptography + 本地密钥文件）。
红线：任何情况下禁止明文落盘（SEC-01）。
"""
import base64
import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from core.errors import CredentialError, DependencyMissing
from core.result_writer import app_data_dir
from core.textio import atomic_write_text, load_json_adaptive

STORE_FILE = "credentials.enc"
KEY_FILE = "vault.key"

logger = logging.getLogger(__name__)
_LOCK = threading.RLock()  # 读-改-写串行化，防并发保存互相覆盖


@dataclass
class Credential:
    name: str = ""
    username: str = ""
    secret: str = ""
    enable: str = ""
    auth_type: str = "password"
    remark: str = ""


def _store_path():
    return app_data_dir() / STORE_FILE


def _key_path():
    return app_data_dir() / KEY_FILE


def _dpapi_encrypt(data):
    try:
        import win32crypt
    except ImportError:
        return None
    blob = win32crypt.CryptProtectData(data, "NetworkToolkit", None, None, None, 0)
    return base64.b64encode(blob).decode("ascii")


def _dpapi_decrypt(text):
    try:
        import win32crypt
    except ImportError:
        return None
    try:
        blob = base64.b64decode(text)
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return data
    except Exception:
        return None


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    key_path = _key_path()
    if not key_path.exists():
        key = Fernet.generate_key()
        with open(str(key_path), "wb") as f:
            f.write(key)
        try:
            os.chmod(str(key_path), 0o600)
        except Exception:
            pass
    with open(str(key_path), "rb") as f:
        return Fernet(f.read())


def _encrypt(plain):
    data = plain.encode("utf-8")
    out = _dpapi_encrypt(data)
    if out is not None:
        return "dpapi", out
    f = _fernet()
    if f is None:
        raise DependencyMissing("缺少加密依赖：请安装 pywin32（DPAPI）或 cryptography（Fernet 降级）")
    return "fernet", f.encrypt(data).decode("ascii")


def _decrypt(cipher, text):
    """解密失败一律抛异常（fail-closed），不再返回 None 冒充"没配凭证"。

    None 会让连接层报"凭证库里没有这条"，把"文件被破坏/换账户导致解不开"
    误判成用户配置问题，现场无从察觉。改为 CredentialError（映射 FAIL_AUTH）。
    """
    if cipher == "dpapi":
        data = _dpapi_decrypt(text)
        if not data:
            raise CredentialError("DPAPI 解密失败（换用户/换机器或凭证被篡改）")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CredentialError("DPAPI 解密结果不是有效 UTF-8") from exc
    if cipher == "fernet":
        f = _fernet()
        if f is None:
            raise DependencyMissing("缺少 cryptography，无法解密凭证")
        try:
            return f.decrypt(text.encode("ascii")).decode("utf-8")
        except Exception as exc:
            raise CredentialError("Fernet 解密失败（凭证被篡改或密钥不匹配）") from exc
    raise CredentialError("未知凭证加密方式：%s" % cipher)


def _load_raw():
    path = _store_path()
    if not path.exists():
        return {"version": 1, "cipher": "dpapi", "items": []}
    try:
        raw = load_json_adaptive(path)
        if not isinstance(raw, dict) or not isinstance(raw.get("items", []), list):
            raise ValueError("凭证库结构不是预期的 dict/items 列表")
        return raw
    except Exception as exc:
        raise CredentialError(
            "凭证库文件损坏或无法解析（%s: %s），已拒绝加载以防静默丢失凭证"
            % (type(exc).__name__, exc)) from exc


def _save_raw(raw):
    # 原子写：断电/崩溃不把凭证库写成半截 JSON（写坏=全部凭证丢失）
    atomic_write_text(_store_path(),
                      json.dumps(raw, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def encryption_status():
    """当前加密方式与告警：dpapi 最强；fernet 密钥与密文同目录，
    只能防随手翻看，防不了能读整个目录的人——必须让用户知道（F10）。"""
    try:
        import win32crypt  # noqa: F401
        return {"cipher": "dpapi", "warning": ""}
    except ImportError:
        pass
    try:
        import cryptography  # noqa: F401
        return {"cipher": "fernet",
                "warning": "未检测到 Windows DPAPI，凭证以 Fernet 加密，"
                           "密钥文件与密文在同一目录，保护强度有限；"
                           "请勿把整个数据目录拷给他人"}
    except ImportError:
        return {"cipher": "none",
                "warning": "缺少加密依赖（pywin32/cryptography），无法保存凭证"}


def list_credentials():
    return [item.get("name", "") for item in _load_raw().get("items", [])
            if isinstance(item, dict)]


def list_credential_meta():
    """凭证元信息列表（不解密）：名称/用户名/类型/备注 + 是否已设密码/enable。

    界面列表与 bridge credential_list 用这个：secret/enable 明文永远
    不离开凭证库，更不进 bridge JSON 或界面回显。
    """
    out = []
    for item in _load_raw().get("items", []):
        if not isinstance(item, dict):
            continue
        out.append({
            "name": item.get("name", ""),
            "username": item.get("username", ""),
            "auth_type": item.get("auth_type", "password"),
            "remark": item.get("remark", ""),
            "has_secret": bool(item.get("secret_enc")),
            "has_enable": bool(item.get("enable_enc")),
        })
    return out


def get_credential(ref):
    """按引用名取解密后的凭证；不存在或解密失败返回 None。"""
    if not ref:
        return None
    raw = _load_raw()
    for item in raw.get("items", []):
        if not isinstance(item, dict) or item.get("name") != ref:
            continue
        secret = _decrypt(item.get("cipher", "dpapi"), item.get("secret_enc", ""))
        enable = _decrypt(item.get("cipher", "dpapi"), item.get("enable_enc", "")) if item.get("enable_enc") else ""
        if secret is None:
            return None
        return Credential(name=ref, username=item.get("username", ""),
                          secret=secret, enable=enable or "",
                          auth_type=item.get("auth_type", "password"),
                          remark=item.get("remark", ""))
    return None


def set_credential(name, username, secret, enable="", auth_type="password", remark=""):
    if not name:
        raise ValueError("凭证名称不能为空")
    if str(auth_type or "password").lower() not in ("password", ""):
        # 密钥认证尚未实现：以前存了 auth_type=key 连接层仍按密码走，
        # 静默假装支持。明确拒绝，等真正实现再开放（F10）
        raise ValueError("暂不支持 auth_type=%s（目前仅密码认证）" % auth_type)
    if not secret:
        # 空 secret 加密后解密必失败（_decrypt 对空数据抛错），存进去等于
        # 把凭证写坏；编辑时留空保留原值的逻辑在调用方处理，不到这里
        raise ValueError("凭证密码不能为空")
    cipher, enc_secret = _encrypt(secret)
    cipher2, enc_enable = _encrypt(enable) if enable else (cipher, "")
    with _LOCK:
        return _set_locked(name, username, enc_secret, enc_enable,
                           auth_type, remark, cipher)


def _set_locked(name, username, enc_secret, enc_enable, auth_type, remark,
                cipher):
    raw = _load_raw()
    items = [i for i in raw.get("items", [])
             if isinstance(i, dict) and i.get("name") != name]
    items.append({
        "name": name,
        "username": username,
        "secret_enc": enc_secret,
        "enable_enc": enc_enable,
        "auth_type": auth_type,
        "remark": remark,
        "cipher": cipher,
    })
    raw["items"] = items
    raw["cipher"] = cipher
    _save_raw(raw)
    return True


def delete_credential(name):
    with _LOCK:
        raw = _load_raw()
        raw["items"] = [i for i in raw.get("items", [])
                        if isinstance(i, dict) and i.get("name") != name]
        _save_raw(raw)
    return True
