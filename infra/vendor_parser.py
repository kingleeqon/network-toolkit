# -*- coding: utf-8 -*-
"""厂商识别 + 配置解析 + CRC 提取（收敛自 getIp.py、extract_ips.py、ALL_CHECK_CRC-2.py）。

纯离线文本解析，无网络依赖。数据驱动：厂商 -> 正则表。
Python 3.8 兼容。
"""
import re
from typing import Dict, List, Optional, Tuple

# ============ 厂商识别 ============

# 阶段一：精确设备类型标识（采集脚本写入文件头部的 device_type，优先级最高）
# 顺序敏感：dptech/fiberhome 需排在 huawei 之前
_DEVICE_TYPE_MARKERS = [
    ("dptech", ("dptech", "DPtech", "DPTECH")),
    ("fiberhome", ("fiberhome", "FiberHome", "FIBERHOME")),
    ("ruijie", ("ruijie_os",)),
    ("zte", ("zte_zxros",)),
    ("h3c", ("hp_comware",)),
    ("cisco", ("cisco_ios",)),
    ("huawei", ("huawei",)),
]

# 阶段二：泛化特征关键词（正文兜底，仅当阶段一未命中时使用）
# 匹配时正文与关键词都转小写（以前只转关键词，正文大写 HUAWEI/COMWARE
# 匹配不到）；fiberhome/dptech 也补进阶段二，不再只能靠文件头标识。
# 顺序：dptech/fiberhome 在前，避免其正文偶含通用词被误判（与阶段一一致）。
_VENDOR_KEYWORDS = [
    ("dptech", ("dptech", "dptech firewall")),
    ("fiberhome", ("fiberhome",)),
    ("huawei", ("huawei", "vrp", "meth", "vlanif")),
    ("h3c", ("h3c", "comware", "vlan-interface")),
    ("cisco", ("cisco", "ios")),
    ("ruijie", ("ruijie", "rgos")),
    ("zte", ("zte", "mgmt_eth", "zxr10")),
]


def detect_vendor(content):
    """从配置文本识别厂商，返回小写厂商名或 'unknown'。

    两阶段：先精确匹配文件头部的设备类型标识（ruijie_os/hp_comware 等），
    未命中再降级到正文泛化关键词。避免正文描述中的偶然关键词（如 "H3C"）误判。
    """
    text = content or ""
    head = text[:2000].lower()

    # 阶段一：设备类型标识
    for vendor, markers in _DEVICE_TYPE_MARKERS:
        for m in markers:
            if m.lower() in head:
                return vendor

    # 阶段二：泛化关键词（正文同样转小写再比）
    body = text[:5000].lower()
    for vendor, keywords in _VENDOR_KEYWORDS:
        for kw in keywords:
            if kw.lower() in body:
                return vendor
    return "unknown"


# ============ 接口 IP / 管理口 / 环回口 ============

# 管理口 / 环回口接口名模式（getIp.py 逻辑）
_MGMT_IFACE_PATTERNS = {
    "huawei": [
        r"interface\s+MEth\d+/\d+/\d+",
        r"interface\s+M-GigabitEthernet\d+/\d+/\d+",
        r"interface\s+Eth-Trunk\d+.*[Mm]anagement",
        r"interface\s+Vlanif\d+.*[Mm]anagement",
    ],
    # 注意：中兴 GEI_ 是普通业务口，不能当管理口（以前误判，业务地址
    # 会混进管理地址）；管理口只认 mgmt_eth。
    "zte": [r"interface\s+mgmt_eth"],
    "h3c": [
        r"interface\s+M-GigabitEthernet\d+/\d+/\d+",
        r"interface\s+Vlan-interface\d+.*[Mm]anagement",
    ],
    "ruijie": [
        r"interface\s+Mgmt\s+0",
        r"interface\s+VLAN\s+\d+.*[Mm]anagement",
    ],
    "cisco": [
        r"interface\s+Management\d+",
        r"interface\s+MgmtEth\d+",
    ],
    "fiberhome": [r"interface\s+[Mm]gmt", r"interface\s+Management\d*"],
    "dptech": [r"interface\s+[Mm]gmt", r"interface\s+Management\d*"],
    # unknown 不再把任意 Vlan 接口当管理口（误报）；只认名字带管理含义的
    "unknown": [
        r"interface\s+[Mm]anagement\d*",
        r"interface\s+[Mm]gmt\d*",
        r"interface\s+[Vv]lan\S*.*[Mm]anagement",
    ],
}
_LOOPBACK_IFACE_PATTERNS = {
    "huawei": [r"interface\s+LoopBack\d+"],
    "zte": [r"interface\s+loopback\d+", r"interface\s+LoopBack\d+"],
    "h3c": [r"interface\s+LoopBack\d+"],
    "ruijie": [r"interface\s+Loopback\s+\d+"],
    "cisco": [r"interface\s+Loopback\d+"],
    "fiberhome": [r"interface\s+[Ll]oopback\d*"],
    "dptech": [r"interface\s+[Ll]oopback\d*"],
    "unknown": [r"interface\s+[Ll]oopback\d*", r"interface\s+[Ll]o\d*"],
}

_IP_ADDR_PATTERNS = [
    r"ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)",
    r"ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+)",
    r"ip\s+address\s+(\d+\.\d+\.\d+\.\d+)",
]


def _valid_ipv4(text):
    """点分四段且每段 0-255（正则 \\d{1,3} 会放过 999.1.1.1）。"""
    parts = str(text or "").split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit() or not 0 <= int(part) <= 255:
            return False
    return True


def _valid_ipv6(text):
    import ipaddress
    try:
        ipaddress.IPv6Address(str(text).strip())
        return True
    except Exception:
        return False


def extract_mgmt_loopback(content):
    """提取管理口/环回口地址，返回 {'vendor','管理地址':[...], '环回口地址':[...]}。

    对应 getIp.py 的 NetworkConfigParser.extract_interfaces。
    """
    vendor = detect_vendor(content)
    mgmt = _extract_addresses(content, _MGMT_IFACE_PATTERNS.get(vendor, _MGMT_IFACE_PATTERNS["unknown"]))
    loop = _extract_addresses(content, _LOOPBACK_IFACE_PATTERNS.get(vendor, _LOOPBACK_IFACE_PATTERNS["unknown"]))
    return {"vendor": vendor, "管理地址": mgmt, "环回口地址": loop}


def _extract_addresses(content, iface_patterns):
    lines = (content or "").split("\n")
    current_iface, current_type = None, None
    out = []
    for line in lines:
        s = line.strip()
        matched = False
        for pattern in iface_patterns:
            if re.match(pattern, s, re.IGNORECASE):
                current_iface = s
                current_type = "iface"
                matched = True
                break
        if matched:
            continue
        if current_iface:
            for p in _IP_ADDR_PATTERNS:
                m = re.search(p, s)
                if m:
                    ip = m.group(1)
                    if not _valid_ipv4(ip):
                        break
                    if len(m.groups()) > 1 and m.group(2):
                        mask = m.group(2)
                        if mask.isdigit() and 0 <= int(mask) <= 32:
                            from infra.ip_utils import cidr_to_mask
                            mask = cidr_to_mask(int(mask))
                        full = "%s/%s" % (ip, mask)
                    else:
                        full = ip
                    if full not in out:
                        out.append(full)
                    break
        if s.startswith("#") or s.startswith("!") or (s.startswith("interface ") and s != current_iface):
            current_iface = None
    return out


# ============ 接口 IP + VRRP 网关（extract_ips.py 逻辑） ============

_INTERFACE_LINE = {
    "huawei": r"^interface\s+(?P<if_name>\S+)",
    "h3c": r"^interface\s+(?P<if_name>\S+)",
    "cisco": r"^interface\s+(?P<if_name>\S+)",
    "ruijie": r"^interface\s+(?P<if_name>\S+)",
    "zte": r"^interface\s+(?P<if_name>\S+)",
    "fiberhome": r"^interface\s+(?P<if_name>\S+)",
    "dptech": r"^interface\s+(?P<if_name>\S+)",
}
# IPv4 三种写法：点分掩码 / 斜杠前缀 / 空格前缀（ip address 10.0.0.1 24）
_IPV4_PATTERN = (
    r"ip\s+address\s+(?P<ip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
    r"(?:\s+(?P<mask>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
    r"|/(?P<prefix>\d{1,2})|\s+(?P<prefix2>\d{1,2})\b)"
)
# IPv6 必须含冒号，避免把 ipv6 address dhcp 的首字母等伪地址匹配进来
_IPV6_PATTERN = r"ipv6\s+address\s+(?P<ipv6>[0-9a-fA-F]*:[0-9a-fA-F:]+)(?:/(?P<prefix>\d{1,3}))?"
_VRRP_VIP = {
    "huawei": r"vrrp\s+vrid\s+\d+\s+virtual-ip\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "h3c": r"vrrp\s+vrid\s+\d+\s+virtual-ip\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "cisco": r"vrrp\s+\d+\s+ip\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "ruijie": r"vrrp\s+\d+\s+ip\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "zte": r"vrrp\s+\d+\s+ip\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "fiberhome": r"vrrp\s+(?:vrid\s+)?\d+\s+(?:virtual-ip|ip)\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
    "dptech": r"vrrp\s+(?:vrid\s+)?\d+\s+(?:virtual-ip|ip)\s+(?P<vip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})",
}
_VLAN_HINT = r"Vlanif|Vlan-interface|VLAN"


def extract_interface_ips(content, vendor=None):
    """提取接口 IP + VRRP 网关（extract_ips.py 逻辑），返回 dict 列表。

    每项含 interface/is_vlan/cidr/gateway/version/has_vrrp/interface_ip/vrrp_ip。
    """
    vendor = (vendor or detect_vendor(content)).lower()
    iface_line = _INTERFACE_LINE.get(vendor, _INTERFACE_LINE["huawei"])
    vrrp_vip = _VRRP_VIP.get(vendor, _VRRP_VIP["huawei"])

    from infra.ip_utils import mask_to_cidr

    # 先按接口切块（块：接口行之后到下一个接口行或块终止符之前）。
    # 终止符 # / ! / return / quit 必须断块：否则最后一块会吞入后续
    # 全局配置（如静态路由、SNMP）里的 ip address，误报到该接口名下。
    blocks = {}  # iface_name -> [lines]
    order = []
    current_iface = None
    for raw in (content or "").split("\n"):
        line = raw.strip()
        m = re.match(iface_line, line, re.IGNORECASE)
        if m:
            current_iface = m.group("if_name")
            if current_iface not in blocks:
                blocks[current_iface] = []
                order.append(current_iface)
            continue
        if line in ("#", "!") or line.lower() in ("return", "quit", "exit"):
            current_iface = None
            continue
        if current_iface:
            blocks[current_iface].append(line)

    results = []
    for iface in order:
        block_lines = blocks[iface]
        # 先在整块内收集全部 VRRP 虚拟 IP（多组 VRRP 不再只留最后一个）
        vrrp_list = []
        for line in block_lines:
            vm = re.search(vrrp_vip, line, re.IGNORECASE)
            if vm:
                vip = vm.group("vip")
                if _valid_ipv4(vip) and not vip.startswith("169.254."):
                    if vip not in vrrp_list:
                        vrrp_list.append(vip)

        def pick_gateway(ip, prefix):
            """多 VRRP 组时优先选与接口 IP 同网段的虚拟 IP。"""
            if not vrrp_list:
                return None
            import ipaddress
            try:
                net = ipaddress.IPv4Network("%s/%d" % (ip, prefix), strict=False)
                for vip in vrrp_list:
                    if ipaddress.IPv4Address(vip) in net:
                        return vip
            except Exception:
                pass
            return vrrp_list[0]

        for line in block_lines:
            m4 = re.search(_IPV4_PATTERN, line, re.IGNORECASE)
            if m4:
                ip = m4.group("ip")
                if _valid_ipv4(ip):
                    if m4.group("mask"):
                        prefix = mask_to_cidr(m4.group("mask")) \
                            if _valid_ipv4(m4.group("mask")) else None
                    else:
                        raw_prefix = m4.group("prefix") or m4.group("prefix2")
                        prefix = int(raw_prefix) if raw_prefix is not None else None
                        if prefix is not None and not 0 <= prefix <= 32:
                            prefix = None
                    if prefix is not None:
                        gateway = pick_gateway(ip, prefix)
                        results.append({
                            "interface": iface,
                            "is_vlan": bool(re.search(_VLAN_HINT, iface, re.IGNORECASE)),
                            "cidr": "%s/%d" % (ip, prefix),
                            "gateway": gateway if gateway else ip,
                            "version": 4,
                            "has_vrrp": gateway is not None,
                            "interface_ip": ip,
                            "vrrp_ip": gateway,
                        })
            m6 = re.search(_IPV6_PATTERN, line, re.IGNORECASE)
            if m6:
                ipv6_addr = m6.group("ipv6")
                prefix = m6.group("prefix") or "64"
                # 合法性：地址须能被 ipaddress 解析、前缀 0-128；
                # dhcp/auto/链路本地不收录
                if (not _valid_ipv6(ipv6_addr)
                        or not prefix.isdigit() or not 0 <= int(prefix) <= 128
                        or ipv6_addr.lower().startswith("fe80:")
                        or "auto" in line.lower() or "dhcp" in line.lower()):
                    continue
                results.append({
                    "interface": iface,
                    "is_vlan": bool(re.search(_VLAN_HINT, iface, re.IGNORECASE)),
                    "cidr": "%s/%s" % (ipv6_addr, prefix),
                    "gateway": ipv6_addr,
                    "version": 6,
                    "has_vrrp": False,
                    "interface_ip": ipv6_addr,
                    "vrrp_ip": None,
                })
    return results


# ============ CRC 提取（ALL_CHECK_CRC-2.py 逻辑） ============

_INTERFACE_PATTERNS = {
    "huawei": r"((?:Eth-Trunk|GigabitEthernet|XGigabitEthernet|100GE|40GE|25GE)\d+(?:/\d+/\d+)?)\s+current state",
    "zte": r"^([a-z]+-\d+/\d+/\d+/\d+|[a-z]+\d+/\d+/\d+)\s+is\s+",
    "ruijie": r"=+\s+((?:GigabitEthernet|HundredGigabitEthernet|TFGigabitEthernet|TenGigabitEthernet)\s+\d+/\d+|AggregatePort\s+\d+)\s*=+",
    "h3c": r"^((?:GigabitEthernet|XGigabitEthernet|HundredGigE|M-GigabitEthernet|Ten-GigabitEthernet)\d+/\d+/\d+|(?:Eth-Trunk|Route-Aggregation)\d+)\s*$",
    "cisco": r"^(Ethernet\d+/\d+|GigabitEthernet\d+/\d+/\d+|TenGigabitEthernet\d+/\d+/\d+|FastEthernet\d+/\d+)\s+is\s+(up|down|administratively down)",
    "fiberhome": r"^\s*Interface\s+(\S+)\s+admin state",
    "dptech": r"^Interface\s+(\S+)\s*$",
}

_CRC_PATTERNS = {
    "huawei": [r"CRC:\s*(\d+)"],
    "zte": [r"In_CRC_ERROR\s+(\d+)"],
    "ruijie": [r"(\d+)\s+input errors,\s*(\d+)\s+CRC,", r"(\d+)\s+CRC"],
    "h3c": [r"CRC:\s*(\d+)", r"(\d+)\s+CRC"],  # 华三真实格式为「N CRC」（数字在前）
    "cisco": [
        r"(\d+)\s+runts\s+(\d+)\s+giants\s+(\d+)\s+CRC/FCS\s+(\d+)\s+no buffer",
        r"(\d+)\s+CRC/FCS",
        r"runts.*?giants.*?(\d+)\s+CRC/FCS",
    ],
    "fiberhome": [r"CRC\s*:\s*(\d+)"],
    "dptech": [r"(\d+)\s+crc_errors", r"crc_errors\s*:\s*(\d+)", r"crc_errors\D*(\d+)"],
}


def _match_crc(line, vendor):
    for pattern in _CRC_PATTERNS.get(vendor, []):
        m = re.search(pattern, line)
        if not m:
            continue
        groups = m.groups()
        if vendor == "ruijie" and len(groups) >= 2:
            return int(groups[1])
        if vendor == "cisco" and pattern == _CRC_PATTERNS["cisco"][0] and len(groups) >= 3:
            return int(groups[2])
        for g in groups:
            try:
                return int(g)
            except (ValueError, TypeError):
                continue
    return None


# 单个接口块最多扫多少行（兜底，防止某台设备回显异常大把整份日志扫穿）。
# 正常应以「下一个接口行」为界；这里只是安全阀，不要当作业务窗口用。
MAX_BLOCK_LINES = 600


def extract_crc_info(content, vendor=None):
    """按接口提取 CRC 值，返回 {接口名: crc值}（ALL_CHECK_CRC-2.py 逻辑）。

    扫描范围是「当前接口行 → 下一个接口行」，不再用固定行数窗口：
    中兴 9916X/9908X 的 CRC 行在第 52~53 行、锐捷个别型号在 43~45 行，
    原先 40 行的窗口会直接放弃 → 整型号 CRC 全读成 0（现场反馈的
    「个别厂商型号 CRC 错误」就是这个）。
    """
    vendor = (vendor or detect_vendor(content)).lower()
    if vendor not in _INTERFACE_PATTERNS:
        return {}
    iface_pattern = _INTERFACE_PATTERNS[vendor]
    lines = (content or "").split("\n")
    crc_info = {}
    current = None
    scan = 0

    for line in lines:
        s = line.strip()
        m = re.search(iface_pattern, s) if vendor in ("fiberhome", "dptech") else re.match(iface_pattern, s)
        if m:
            if current and current not in crc_info:
                crc_info[current] = 0
            current = m.group(1)
            if vendor == "ruijie":
                current = current.replace(" ", "")
            scan = 0
            continue
        if not current:
            continue
        scan += 1
        val = _match_crc(s, vendor)      # 命中即取（同一块只认第一处）
        if val is not None:
            crc_info[current] = val
            current = None
            scan = 0
            continue
        if scan >= MAX_BLOCK_LINES:
            crc_info[current] = 0
            current = None
            scan = 0
    if current and current not in crc_info:
        crc_info[current] = 0
    return crc_info


# 接口描述：各行格式基本都是 "Description: xxx"（华三/华为/中兴/锐捷/烽火/迪普都认）
_DESC_RE = re.compile(r"^\s*(?:Description|description|描述)\s*[:：]\s*(.+?)\s*$")

# 没配描述时各厂商的占位值，以及华三那种自动生成的 "<接口名> Interface"
_DESC_PLACEHOLDERS = {"NO_USE", "NONE", "NULL", "-", "--", "/", ""}


def _clean_desc(value, iface):
    """过滤占位描述（NO_USE / 华三的「<接口名> Interface」等）。"""
    text = (value or "").strip()
    if text.upper() in _DESC_PLACEHOLDERS:
        return ""
    if text.lower() == ("%s interface" % iface).lower():
        return ""
    return text


def extract_interface_desc(content, vendor=None):
    """按接口提取描述，返回 {接口名: 描述}（没配描述的接口不出现在结果里）。

    复用 extract_crc_info 的接口识别规则，取每个接口块里第一处
    Description 行；占位值（NO_USE、华三默认的「X Interface」）会被过滤掉。
    """
    vendor = (vendor or detect_vendor(content)).lower()
    if vendor not in _INTERFACE_PATTERNS:
        return {}
    iface_pattern = _INTERFACE_PATTERNS[vendor]
    out = {}
    current = None
    for line in (content or "").split("\n"):
        s = line.strip()
        m = (re.search(iface_pattern, s) if vendor in ("fiberhome", "dptech")
             else re.match(iface_pattern, s))
        if m:
            current = m.group(1)
            if vendor == "ruijie":
                current = current.replace(" ", "")
            continue
        if current and current not in out:
            hit = _DESC_RE.match(s)
            if hit:
                desc = _clean_desc(hit.group(1), current)
                if desc:
                    out[current] = desc
                current = None
    return out
