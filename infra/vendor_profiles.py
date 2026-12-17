# -*- coding: utf-8 -*-
"""厂商适配配置加载（对应 PRD FR-140）。

driver: netmiko | paramiko；netmiko 需同时提供 netmiko_device_type。
新增厂商原则上只改 vendor_profiles.json，不改代码。
"""
import copy
import json
import logging
from pathlib import Path

from core.textio import load_json_adaptive

logger = logging.getLogger(__name__)
from typing import Dict, Optional

DEFAULT_PROFILE = {
    "driver": "netmiko",
    "netmiko_device_type": "autodetect",
    "paging": "",
    "encoding": "utf-8",
    "cmds": {"config": "display current-configuration"},
}

_PROFILES = None
_PROFILES_PATH = Path(__file__).parent / "vendor_profiles.json"
# 本地定制版（含现场 IP 名单）不进仓库；缺失时回退脱敏默认配置，
# 保证从 GitHub 下载/Release 解压后 7 家厂商仍可采集。
_EXAMPLE_PATH = Path(__file__).parent / "vendor_profiles.example.json"


def _load():
    global _PROFILES
    if _PROFILES is not None:
        return _PROFILES
    path = _PROFILES_PATH if _PROFILES_PATH.exists() else _EXAMPLE_PATH
    try:
        data = load_json_adaptive(path)
        if not isinstance(data, dict) or not isinstance(data.get("vendors"), dict):
            raise ValueError("vendor_profiles.json 结构应为 {vendors: {...}}")
        _PROFILES = data
    except Exception as exc:
        # 不再静默变 {}：整表失效时所有厂商变“不支持”且无从排查，
        # 至少日志里留一句明确原因（F14）
        logger.error("厂商配置加载失败（%s），全部厂商将按未收录处理：%s",
                     path, exc)
        _PROFILES = {"vendors": {}, "_load_error": str(exc)}
    return _PROFILES


def reload_profiles():
    global _PROFILES
    _PROFILES = None
    return _load()


def get_profile(vendor):
    """按厂商名或别名取配置；未识别返回默认模板（调用方需告警，见 EH-15）。"""
    profiles = _load()
    key = (vendor or "").strip().lower()
    # 深拷贝：浅拷贝时嵌套 dict/list 与全局配置共享，调用方改一处污染全局
    if not key:
        return copy.deepcopy(DEFAULT_PROFILE), False
    if key in profiles.get("vendors", {}):
        return copy.deepcopy(profiles["vendors"][key]), True
    for name, cfg in profiles.get("vendors", {}).items():
        if key in [a.lower() for a in cfg.get("aliases", [])]:
            return copy.deepcopy(cfg), True
    return copy.deepcopy(DEFAULT_PROFILE), False


def all_profiles():
    return copy.deepcopy(_load().get("vendors", {}))


def load_error():
    """厂商配置加载错误（无错误返回空串），供自检/UI 明确提示。"""
    return str(_load().get("_load_error") or "")


def match_vendor(vendor):
    """返回该厂商的标准 key；未收录返回 ""。

    清单里的厂商值五花八门（HUAWEI / 华为 / h3c / CISCO / 锐捷），
    统一归一到标准 key，未收录的直接判定为"不支持采集"。
    """
    profiles = _load().get("vendors", {})
    key = (vendor or "").strip().lower()
    if not key:
        return ""
    if key in profiles:
        return key
    for name, cfg in profiles.items():
        if key in [a.lower() for a in cfg.get("aliases", [])]:
            return name
    return ""


def supported_vendors():
    """已收录（可采集）的厂商标准 key 集合。"""
    return set(_load().get("vendors", {}).keys())


def filter_supported(devices):
    """把设备分成 (可采集, 不支持)。不支持的按厂商汇总返回。"""
    ok, bad = [], {}
    for d in devices:
        if match_vendor(d.vendor):
            ok.append(d)
        else:
            bad[d.vendor or "(空)"] = bad.get(d.vendor or "(空)", 0) + 1
    return ok, bad


def get_cmd(vendor, cmd_key, device_name=None):
    """取命令；烽火这类按产品分流的厂商会按设备名选（DP/FW1000 → 防火墙）。"""
    cfg, _ = get_profile(vendor)
    product = get_product(vendor, device_name)
    if product:
        sub = cfg.get("products", {}).get(product, {})
        cmd = sub.get("cmds", {}).get(cmd_key)
        if cmd:
            return cmd
    return cfg.get("cmds", {}).get(cmd_key, "")


def get_product(vendor, device_name=None):
    """返回厂商产品类型：switch | firewall | None。

    声明了 products 的厂商按设备名（name_marks）分产品：
    厂商列写「烽火」但设备名含 DP / FW1000 的是迪普防火墙（firewall），
    其余是烽火交换机（switch），与现场脚本 detect_fiberhome_product 一致。
    其余厂商直接用 product 字段（如迪普恒为 firewall）。
    """
    cfg, _ = get_profile(vendor)
    products = cfg.get("products") or {}
    if products:
        default = cfg.get("product") or "switch"
        marks = products.get("firewall", {}).get("name_marks") or []
        name = (device_name or "").upper()
        if marks and any(m.upper() in name for m in marks):
            return "firewall"
        return default
    return cfg.get("product")


def get_paging_cmd(vendor, device_ip=None, device_name=None, for_backup=False):
    """登录后要发的"关闭分屏"命令。

    - 华为：screen-length 0 temporary
    - 思科/锐捷/中兴：terminal length 0
    - 烽火：接口采集统一 terminal length 0（交换机），
      配置备份按 IP 名单分（现场脚本 netmiko_SSH.py 的那批 IP 用 terminal line 0）
    """
    cfg, _ = get_profile(vendor)
    by_ip = cfg.get("paging_off_by_ip") or {}
    if for_backup and by_ip:
        # 迪普防火墙（厂商列写烽火、设备名含 DP/FW1000）按产品用 terminal line 0，
        # 其余交换机按现场脚本的 IP 名单来
        product = get_product(vendor, device_name)
        if product == "firewall":
            sub = cfg.get("products", {}).get("firewall", {}) or {}
            if sub.get("paging_off"):
                return sub["paging_off"]
        ips = by_ip.get("ips") or []
        if device_ip in ips:
            return by_ip.get("cmd", "")
        return by_ip.get("default", "")
    if cfg.get("driver") == "paramiko":
        product = get_product(vendor, device_name)
        sub = cfg.get("products", {}).get(product, {})
        if sub.get("paging_off"):
            return sub["paging_off"]
        return cfg.get("cmds", {}).get("paging_off", "")
    return cfg.get("paging_cmd", "")


def get_device_type_label(vendor, device_name=None):
    """写进日志首行的设备类型标识（解析器靠它准确识别厂商）。

    厂商列写「烽火」的设备里，设备名含 DP / FW1000 的是迪普防火墙
    （现场脚本 detect_fiberhome_product），要标 DPtech 按迪普规则解析；
    其余是烽火交换机，标 FiberHome。厂商列本身写「迪普」的一律 DPtech。
    """
    key = match_vendor(vendor)
    if key in ("dipu", "dptech", "dp"):
        # 迪普统一标 DPtech
        return "DPtech"
    if key == "fiberhome":
        # 烽火桶内按设备名分产品：DP/FW1000 → 迪普防火墙
        return "DPtech" if get_product(vendor, device_name) == "firewall" else "FiberHome"

    # 其余厂商：优先用配置里的 netmiko_device_type，缺失则回退到标准 key
    cfg, _ = get_profile(vendor)
    label = cfg.get("netmiko_device_type") or ""
    return label or key


def get_end_marker(vendor, cmd_key, device_name=None):
    """该命令的结束标记（如烽火配置的 !end）；没有则返回空串。

    烽火的 show running-config 以 !end 收尾：按提示符判定会读不全，
    必须读到 !end 才算完整（现场脚本 netmiko_SSH.py 的判定条件）。
    """
    cfg, _ = get_profile(vendor)
    product = get_product(vendor, device_name)
    if product:
        sub = cfg.get("products", {}).get(product, {}) or {}
        marker = (sub.get("end_markers") or {}).get(cmd_key)
        if marker:
            return marker
    return (cfg.get("end_markers") or {}).get(cmd_key, "")


def get_e1000(ip):
    """该 IP 是否需要 E1000 特殊处理（进 vty 改屏显）。"""
    cfg = _load().get("e1000") or {}
    return bool(ip) and ip in (cfg.get("ips") or [])


def get_e1000_sequence():
    """返回 (进入命令列表, 退出命令列表)。"""
    cfg = _load().get("e1000") or {}
    return list(cfg.get("enter") or []), list(cfg.get("exit") or [])

