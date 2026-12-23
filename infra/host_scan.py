# -*- coding: utf-8 -*-
"""网段存活扫描与单机深度探测（纯 Python，无 nmap / pysnmp 依赖）。

- alive_scan: 并发 ping 整个 /24，返回 [(ip, PingResult), ...]
- deep_scan:  TTL 推测 OS + 主机名反查 + SNMP sysDescr + TCP 全端口扫描
线程约束：本模块只做计算/网络 IO，不碰任何 Tk 控件。
Python 3.8 兼容：类型注解一律 typing。
"""
import ipaddress
import random
import re
import socket
import struct
import subprocess
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from typing import Any, Callable, Dict, List, Optional, Tuple

_RE_TTL = re.compile(r"(?:TTL|ttl|生存时间)\s*[=:]\s*(\d+)")
_RE_RTT = re.compile(r"(?:时间|time)\s*[=<]\s*([\d.]+)\s*ms", re.I)

# 全端口扫描的默认并发与超时：65535 端口 / 500 并发 × 0.15s ≈ 20s（全开放时更久）
DEFAULT_PORT_WORKERS = 500
DEFAULT_PORT_TIMEOUT = 0.15


def _parse_one(part, max_hosts):
    """解析单个条目（CIDR / 起止 / 单 IP），返回 IP 字符串列表。"""
    if "/" in part:
        try:
            net = ipaddress.ip_network(part, strict=False)
        except ValueError as exc:
            raise ValueError("网段格式非法：%s" % exc)
        if net.version != 4:
            raise ValueError("扫描只支持 IPv4：%s" % part)
        if net.num_addresses > max_hosts:
            raise ValueError("网段 %s 含 %d 个地址，超过上限 %d"
                             % (part, net.num_addresses, max_hosts))
        # CIDR 用 hosts()：自动排除网络号与广播号（/24 的 .0/.255 不是
        # 主机 IP）。/31、/32 按 RFC 3021 hosts() 会返回全部地址。
        return [str(ip) for ip in net.hosts()]
    if "-" in part:
        start_s, end_s = [s.strip() for s in part.split("-", 1)]
        try:
            start = ipaddress.ip_address(start_s)
        except ValueError as exc:
            raise ValueError("起始 IP 格式非法：%s" % exc)
        if start.version != 4:
            raise ValueError("扫描只支持 IPv4：%s" % part)
        # 结束地址支持简写：完整 IP、或只写末位（如 192.168.1.10-50）
        try:
            end = ipaddress.ip_address(end_s)
        except ValueError:
            try:
                end = ipaddress.ip_address(
                    start_s.rsplit(".", 1)[0] + "." + end_s)
            except ValueError:
                raise ValueError("结束 IP 格式非法：%s（可用 192.168.1.50 或 50）"
                                 % end_s)
        if int(start) > int(end):
            raise ValueError("起始 IP 不能大于结束 IP：%s" % part)
        count = int(end) - int(start) + 1
        if count > max_hosts:
            raise ValueError("扫描范围 %s 共 %d 个地址，超过上限 %d"
                             % (part, count, max_hosts))
        return [str(ipaddress.ip_address(n))
                for n in range(int(start), int(end) + 1)]
    try:
        ip = ipaddress.ip_address(part)
    except ValueError:
        raise ValueError("无法识别的地址：%s（支持 CIDR / 起止范围 / 单 IP）" % part)
    if ip.version != 4:
        raise ValueError("扫描只支持 IPv4：%s" % part)
    return [str(ip)]


def parse_network(text, max_hosts=256):
    """解析扫描范围，返回去重、按数值排序的 IP 列表（最多 max_hosts）。

    支持单个或混合多个条目（逗号/分号/空格/换行分隔）：
      - CIDR：192.168.1.0/24（/25~/30 也可以），自动排除网络号与
        广播号（.0/.255 不是主机 IP），/24 实扫 254 个
      - 起止：192.168.1.10-192.168.1.50，简写 192.168.1.10-50
        （手输范围按原样扫，不剔除任何地址）
      - 单 IP：192.168.1.5
    例："192.168.1.0/28, 10.0.0.10-20 172.16.0.1"
    """
    text = str(text or "").strip()
    if not text:
        raise ValueError("请填写扫描范围")
    parts = [p for p in re.split(r"[,，;；\s]+", text) if p]
    seen = set()
    for part in parts:
        for ip in _parse_one(part, max_hosts):
            seen.add(ip)
    if not seen:
        raise ValueError("没有解析出任何 IP")
    if len(seen) > max_hosts:
        raise ValueError("扫描范围共 %d 个地址，超过上限 %d，请缩小范围"
                         % (len(seen), max_hosts))
    return sorted(seen, key=lambda s: int(ipaddress.ip_address(s)))


def ping_once(ip, timeout_ms=600, ttl=255):
    """单次 ping，返回 (alive, rtt_ms, ttl, raw_text)。"""
    cmd = ["ping", "-n", "1", "-w", str(int(timeout_ms)),
           "-i", str(int(ttl)), ip]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, _ = proc.communicate(timeout=max(2, int(timeout_ms) / 1000.0 + 3))
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    except OSError as exc:
        return False, None, None, "ping 执行失败：%s" % exc
    from core.textio import decode_bytes
    text = decode_bytes(out)
    m = _RE_RTT.search(text)
    t = _RE_TTL.search(text)
    rtt = float(m.group(1)) if m else None
    hop = int(t.group(1)) if t else None
    return (rtt is not None), rtt, hop, text


def alive_scan(ips, timeout_ms=600, ttl=255, concurrency=64,
               cancel_event=None, on_one=None, progress=None,
               resolve_names=False):
    """并发 ping 所有 IP。

    on_one(ip, alive, rtt, ttl, name) 每完成一个立刻回调（UI 逐格着色）；
    progress(done, total) 每完成一个回调进度。
    resolve_names=True 时对存活 IP 反查主机名（DNS PTR + NBNS 兜底，
    与 ping 并行，不拖慢整体进度）。
    """
    total = len(ips)
    done = 0
    out = []
    lock = threading.Lock()

    def work(ip):
        if cancel_event is not None and cancel_event.is_set():
            return ip, (False, None, None, "已取消", "")
        alive, rtt, hop, raw = ping_once(ip, timeout_ms, ttl)
        name = ""
        if alive and resolve_names:
            try:
                name = reverse_hostname(ip)
            except Exception:
                name = ""
        return ip, (alive, rtt, hop, raw, name)

    # 不用 with/as_completed 死等：取消后未启动的直接放弃、在途 ping
    # 由各自超时收尾，扫描立即返回（与 TaskContext.run_parallel 同口径）。
    # 以前 as_completed 会把剩余 IP 逐个跑完（每台都回"已取消"行），
    # /24 段取消后还要等一轮并发排空才停。
    pool = ThreadPoolExecutor(max_workers=max(1, int(concurrency)))
    try:
        futures = {pool.submit(work, ip): ip for ip in ips}
        pending = set(futures)
        while pending:
            if cancel_event is not None and cancel_event.is_set():
                for f in pending:
                    f.cancel()
                break
            done_set, pending = wait(pending, timeout=0.2,
                                     return_when=FIRST_COMPLETED)
            for fut in done_set:
                ip = futures[fut]
                name = ""
                try:
                    _ip, (alive, rtt, hop, raw, name) = fut.result()
                except Exception as exc:
                    alive, rtt, hop, raw = False, None, None, str(exc)
                with lock:
                    done += 1
                    out.append((ip, alive, rtt, hop, raw, name))
                if on_one:
                    try:
                        on_one(ip, alive, rtt, hop, name)
                    except Exception:
                        pass
                if progress:
                    try:
                        progress(done, total)
                    except Exception:
                        pass
    finally:
        pool.shutdown(wait=False)
    return out


def guess_os(ttl):
    """按 TTL 推测 OS 类型（仅参考值，经过路由会递减）。"""
    if ttl is None:
        return "未知"
    if ttl >= 240:
        return "Unix/网络设备 (TTL≈255)"
    if ttl >= 120:
        return "Windows (TTL≈128)"
    if ttl >= 60:
        return "Linux/Unix (TTL≈64)"
    if ttl >= 30:
        return "路由器/防火墙 (TTL≈32)"
    return "未知 (TTL=%d)" % ttl


def _nbns_node_status(ip, port=137, timeout=0.8):
    """NBNS Node Status（nbtstat -A 同款，纯 Python），取 Windows 主机名。

    内网常没配反向 DNS，PTR 查不到时靠 NetBIOS 兜底；非 Windows 主机
    不应答就返回空。port 参数留给测试注入假服务。
    """
    tid = random.randint(0, 0xFFFF)
    # NBNS 一级编码：16 字节（15 名 + 1 后缀 0x00）→ 32 个 A-P 字符
    raw16 = (("*" + " " * 15)[:15]).encode("ascii") + b"\x00"
    enc = b"".join(bytes([0x41 + (b >> 4), 0x41 + (b & 0x0F)])
                   for b in raw16)
    qname = bytes([32]) + enc + b"\x00"
    pkt = (struct.pack(">HHHHHH", tid, 0x0000, 1, 0, 0, 0)
           + qname + struct.pack(">HH", 0x0021, 0x0001))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(pkt, (ip, port))
        data, _ = sock.recvfrom(2048)
    except Exception:
        return ""
    finally:
        sock.close()
    try:
        off = 12
        if (data[off] & 0xC0) == 0xC0:        # 跳过问题段（含压缩指针）
            off += 2
        else:
            while off < len(data) and data[off]:
                off += 1 + data[off]
            off += 1
        off += 4                              # qtype + qclass
        if (data[off] & 0xC0) == 0xC0:        # 答案段名字
            off += 2
        else:
            while off < len(data) and data[off]:
                off += 1 + data[off]
            off += 1
        atype, _acl, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
        off += 10
        if atype != 0x0021 or off + rdlen > len(data):
            return ""
        rdata = data[off:off + rdlen]
        n = rdata[0]
        names = []
        pos = 1
        for _ in range(min(n, (len(rdata) - 1) // 18)):
            raw = rdata[pos:pos + 15].decode("ascii", "ignore").strip()
            suffix = rdata[pos + 15]
            flags = struct.unpack(">H", rdata[pos + 16:pos + 18])[0]
            names.append((raw, suffix, flags))
            pos += 18
    except Exception:
        return ""
    # 优先「唯一（非组）」的 0x00 工作站名，再退任意唯一名
    for raw, suffix, flags in names:
        if raw and not (flags & 0x8000) and suffix == 0x00:
            return raw
    for raw, suffix, flags in names:
        if raw and not (flags & 0x8000):
            return raw
    return names[0][0] if names else ""


def _ptr_query_packet(tid, ip, qclass=1):
    """构造反向 PTR 查询包（标准 DNS 报文格式，LLMNR / mDNS 通用）。"""
    labels = list(reversed(ip.split("."))) + ["in-addr", "arpa"]
    qname = b"".join(bytes([len(l)]) + l.encode("ascii") for l in labels)
    return (struct.pack(">HHHHHH", tid, 0x0000, 1, 0, 0, 0)
            + qname + b"\x00" + struct.pack(">HH", 12, qclass))


def _skip_dns_name(data, off):
    """跳过 DNS 名字字段，返回其后偏移（支持 0xC0 压缩指针）。"""
    while off < len(data):
        n = data[off]
        if (n & 0xC0) == 0xC0:
            return off + 2
        if n == 0:
            return off + 1
        off += 1 + n
    return off


def _decode_dns_name(data, off, depth=0):
    """解析 DNS 名字（支持压缩指针），返回 (点分名, 其后偏移)。"""
    parts = []
    while off < len(data) and depth < 20:
        n = data[off]
        if (n & 0xC0) == 0xC0:
            ptr = struct.unpack(">H", data[off:off + 2])[0] & 0x3FFF
            name, _ = _decode_dns_name(data, ptr, depth + 1)
            if name:
                parts.append(name)
            break
        if n == 0:
            break
        parts.append(data[off + 1:off + 1 + n].decode("ascii", "ignore"))
        off += 1 + n
    return ".".join(parts), off


def _parse_ptr_answer(data):
    """从 DNS/LLMNR/mDNS 应答里取第一个 PTR 目标名，失败返回空。"""
    try:
        qd, an = struct.unpack(">HH", data[4:8])
        off = 12
        for _ in range(qd):
            off = _skip_dns_name(data, off) + 4
        for _ in range(an):
            off = _skip_dns_name(data, off)
            atype, _acl, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            if atype == 12:
                name, _ = _decode_dns_name(data, off)
                if name:
                    return name.rstrip(".")
            off += rdlen
    except Exception:
        return ""
    return ""


def _strip_dotlocal(name):
    return name[:-6] if name.lower().endswith(".local") else name


def _llmnr_reverse(ip, timeout=0.6, port=5355):
    """LLMNR 探测主机名（反向 PTR 单播直发目标 5355）。

    说明：RFC 4795 的 LLMNR 是正向协议（名字→IP），反向 PTR 属于探测性
    用法，systemd-resolved 等实现会应答，Windows 自带应答器通常忽略
    （它没有反向能力，名字主要靠 NBNS）。失败返回空，不影响后续兜底。
    """
    pkt = _ptr_query_packet(random.randint(0, 0xFFFF), ip)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(pkt, (ip, port))
        data, _ = sock.recvfrom(2048)
    except Exception:
        return ""
    finally:
        sock.close()
    return _strip_dotlocal(_parse_ptr_answer(data))


def _mdns_reverse(ip, timeout=0.6, addr="224.0.0.251", port=5353):
    """mDNS 反向 PTR（RFC 6762），链路上查 Zeroconf 主机名的实用方法。

    向组播 224.0.0.251:5353 查询 x.x.x.x.in-addr.arpa，macOS/打印机/
    avahi 等 Zeroconf 设备会应答；QCLASS 置 QU 位（0x8001）要求单播应答，
    本机不用绑 5353/加组播组也能收到。LLMNR 被微软淘汰后的同族继任者。
    """
    pkt = _ptr_query_packet(random.randint(0, 0xFFFF), ip, qclass=0x8001)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.sendto(pkt, (addr, port))
        data, _ = sock.recvfrom(2048)
    except Exception:
        return ""
    finally:
        sock.close()
    return _strip_dotlocal(_parse_ptr_answer(data))


def reverse_hostname(ip, timeout=1.5):
    """主机名解析：DNS PTR → NBNS → LLMNR → mDNS 逐级兜底。

    内网常没配反向 DNS，只靠 gethostbyaddr 永远拿不到名字；NBNS 是
    Windows 局域网的机器名协议，无需 DNS。PTR 用 daemon 线程 + join
    超时兜底（gethostbyaddr 在 DNS 不可达时会卡好几秒）。
    """
    box = {}

    def work():
        try:
            box["name"] = socket.gethostbyaddr(ip)[0]
        except Exception:
            box["name"] = ""

    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    name = box.get("name", "")
    if name:
        return name
    for fn, to in ((_nbns_node_status, min(0.8, timeout)),
                   (_llmnr_reverse, min(0.6, timeout)),
                   (_mdns_reverse, min(0.6, timeout))):
        try:
            name = fn(ip, timeout=to)
        except Exception:
            name = ""
        if name:
            return name
    return ""


# ——— SNMP v1 查询（标准 BER，无第三方库）———
# sysDescr (1.3.6.1.2.1.1.1.0) / sysName (1.3.6.1.2.1.1.5.0) 的 BER 编码
_OID_SYSDESCR = bytes([0x2B, 0x06, 0x01, 0x02, 0x01, 0x01, 0x01, 0x00])
_OID_SYSNAME = bytes([0x2B, 0x06, 0x01, 0x02, 0x01, 0x01, 0x05, 0x00])


def _ber_len(n):
    if n < 128:
        return bytes([n])
    b = []
    while n:
        b.insert(0, n & 0xFF)
        n >>= 8
    return bytes([0x80 | len(b)]) + bytes(b)


def _ber_tlv(tag, payload):
    return bytes([tag]) + _ber_len(len(payload)) + payload


def _snmp_get(ip, oid, community="public", timeout=0.8):
    """UDP 161 发 SNMPv1 GetRequest，解析响应里可打印的 OCTET STRING。"""
    varbind = _ber_tlv(0x30, _ber_tlv(0x06, oid) + _ber_tlv(0x05, b""))
    pdu = _ber_tlv(0xA0, _ber_tlv(0x02, b"\x00") + _ber_tlv(0x02, b"\x00")
                   + _ber_tlv(0x02, b"\x00") + _ber_tlv(0x30, varbind))
    comm = community.encode("ascii", "ignore")
    packet = (_ber_tlv(0x30,
                       _ber_tlv(0x02, b"\x01") + _ber_tlv(0x04, comm) + pdu))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(packet, (ip, 161))
        data, _ = sock.recvfrom(8192)
    except Exception:
        return ""
    finally:
        sock.close()
    # 在响应里找 OCTET STRING 且内容可打印（sysDescr）
    i = data.find(b"\x04")
    while i >= 0:
        try:
            j = i + 1
            n = data[j]
            if n & 0x80:
                k = n & 0x7F
                n = int.from_bytes(data[j + 1:j + 1 + k], "big")
                j += 1 + k
            val = data[j + 1:j + 1 + n]
            if 4 <= len(val) <= 512:
                s = val.decode("utf-8", "ignore").strip()
                if s and all(ch.isprintable() or ch in "\r\n\t" for ch in s):
                    return s[:300]
        except Exception:
            pass
        i = data.find(b"\x04", i + 1)
    return ""


def guess_vendor(sysdescr):
    s = (sysdescr or "").lower()
    for key, label in (("huawei", "华为"), ("h3c", "H3C"), ("cisco", "思科"),
                       ("ruijie", "锐捷"), ("zte", "中兴"), ("dlink", "D-Link"),
                       ("mikrotik", "MikroTik"), ("linux", "Linux"),
                       ("windows", "Windows")):
        if key in s:
            return label
    return sysdescr.split(",")[0][:60] if sysdescr else ""


def scan_ports(ip, start=1, end=65535, timeout=DEFAULT_PORT_TIMEOUT,
               workers=DEFAULT_PORT_WORKERS, cancel_event=None, progress=None):
    """TCP connect 全端口扫描，返回开放端口列表。

    用 raw socket connect_ex，并发池控制资源；每完成一批回调进度。
    """
    opened = []
    lock = threading.Lock()
    done = 0
    total = end - start + 1

    def probe(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            return port if s.connect_ex((ip, port)) == 0 else None
        except Exception:
            return None
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {pool.submit(probe, p): p for p in range(start, end + 1)}
        for fut in as_completed(futures):
            port = futures[fut]
            done += 1
            try:
                if fut.result() is not None:
                    with lock:
                        opened.append(port)
            except Exception:
                pass
            if progress and done % 512 == 0:
                try:
                    progress(done, total)
                except Exception:
                    pass
            if cancel_event is not None and cancel_event.is_set():
                for f in futures:
                    f.cancel()
                break
    return sorted(opened)


def common_service(port):
    return {
        20: "FTP-DATA", 21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP",
        53: "DNS", 80: "HTTP", 110: "POP3", 123: "NTP", 135: "RPC",
        139: "NetBIOS", 143: "IMAP", 161: "SNMP", 179: "BGP", 389: "LDAP",
        443: "HTTPS", 445: "SMB", 512: "rlogin", 513: "rsh", 514: "syslog",
        515: "LPD", 587: "SMTP-TLS", 631: "IPP", 873: "rsync", 993: "IMAPS",
        995: "POP3S", 1080: "SOCKS", 1433: "MSSQL", 1521: "Oracle",
        1723: "PPTP", 1883: "MQTT", 2049: "NFS", 2121: "FTP-ALT",
        2375: "Docker", 3306: "MySQL", 3389: "RDP", 4443: "HTTPS-ALT",
        5000: "Flask", 5060: "SIP", 5432: "PostgreSQL", 5601: "Kibana",
        5900: "VNC", 6000: "X11", 6379: "Redis", 6443: "K8s-API",
        7001: "WebLogic", 8000: "HTTP-8000", 8008: "HTTP-8008",
        8069: "Odoo", 8080: "HTTP-8080", 8088: "HTTP-8088",
        8443: "HTTPS-8443", 8888: "HTTP-8888", 9000: "Portainer",
        9090: "Prometheus", 9200: "Elasticsearch", 10000: "Webmin",
        27017: "MongoDB",
    }.get(port, "")


# ——— SMB2 探测（纯 Python，无第三方库）———
# 深度扫描可选启用：Session Setup 的 NTLMSSP 挑战报文带机器名/域名
# （MsvAv* 字段），是 Windows 主机最可靠的名字/域来源之一。
# 只做 SMB2（Vista+ 均支持）；SMB1-only 老设备不覆盖。
_SMB_DIALECTS = {0x0202: "SMB 2.0.2", 0x0210: "SMB 2.1", 0x0300: "SMB 3.0",
                 0x0302: "SMB 3.0.2", 0x0311: "SMB 3.1.1"}


def _nbss(payload):
    """NetBIOS 会话头（0x00 + 3 字节大端长度）+ 载荷。"""
    return b"\x00" + struct.pack(">I", len(payload))[1:] + payload


def _smb2_header(command, mid, status=0):
    return (b"\xfeSMB"
            + struct.pack("<HH", 64, 0)         # StructureSize, CreditCharge
            + struct.pack("<I", status)         # Status
            + struct.pack("<HH", command, 1)    # Command, CreditRequest
            + struct.pack("<II", 0, 0)          # Flags, NextCommand
            + struct.pack("<Q", mid)            # MessageId
            + struct.pack("<II", 0, 0)          # ProcessId, TreeId
            + struct.pack("<Q", 0)              # SessionId
            + b"\x00" * 16)                     # Signature


def _smb2_negotiate_request():
    body = (struct.pack("<HH", 36, 4)           # StructureSize, DialectCount
            + struct.pack("<HH", 1, 0)          # SecurityMode, Reserved
            + struct.pack("<I", 0)              # Capabilities
            + b"\x11" * 16                      # ClientGuid
            + b"\x00" * 8                       # ClientStartTime
            + struct.pack("<4H", 0x0202, 0x0210, 0x0300, 0x0302))
    return _nbss(_smb2_header(0, 0) + body)


def _ntlm_negotiate_message():
    flags = (0x00000001 | 0x00000004 | 0x00000200 | 0x00008000
             | 0x00080000 | 0x00800000 | 0x20000000 | 0x80000000)
    return (b"NTLMSSP\x00" + struct.pack("<I", 1) + struct.pack("<I", flags)
            + struct.pack("<HHI", 0, 0, 32)     # DomainName 空
            + struct.pack("<HHI", 0, 0, 32))    # Workstation 空


def _smb2_session_setup_request(mid, ntlm_msg):
    sec_off = 64 + 24
    body = (struct.pack("<HBB", 25, 0, 1)       # StructureSize, Flags, SecurityMode
            + struct.pack("<II", 0, 0)          # Capabilities, Channel
            + struct.pack("<HH", sec_off, len(ntlm_msg))
            + struct.pack("<Q", 0))             # PreviousSessionId
    return _nbss(_smb2_header(1, mid) + body + ntlm_msg)


def _recv_nbss(sock):
    hdr = b""
    while len(hdr) < 4:
        chunk = sock.recv(4 - len(hdr))
        if not chunk:
            raise OSError("连接被关闭")
        hdr += chunk
    ln = int.from_bytes(hdr[1:4], "big")
    body = b""
    while len(body) < ln:
        chunk = sock.recv(ln - len(body))
        if not chunk:
            break
        body += chunk
    return body


def _parse_ntlm_challenge(blob):
    """解析 NTLMSSP CHALLENGE_MESSAGE：机器名/域名（MsvAv* 字段）。"""
    i = blob.find(b"NTLMSSP\x00")
    if i < 0 or len(blob) < i + 48 or blob[i + 8:i + 12] != b"\x02\x00\x00\x00":
        return {}
    tlen, tmax, toff = struct.unpack("<HHI", blob[i + 12:i + 20])
    ilen, imax, ioff = struct.unpack("<HHI", blob[i + 40:i + 48])
    out = {"target": "", "nb_computer": "", "nb_domain": "",
           "dns_computer": "", "dns_domain": ""}
    if toff and i + toff + tlen <= len(blob):
        out["target"] = blob[i + toff:i + toff + tlen].decode("utf-16-le", "ignore")
    info = blob[i + ioff:i + ioff + ilen] if ioff and ilen else b""
    av_map = {1: "nb_computer", 2: "nb_domain", 3: "dns_computer",
              4: "dns_domain"}
    pos = 0
    while pos + 4 <= len(info):
        aid, alen = struct.unpack("<HH", info[pos:pos + 4])
        pos += 4
        if aid == 0 or pos + alen > len(info):
            break
        if aid in av_map:
            out[av_map[aid]] = info[pos:pos + alen].decode("utf-16-le", "ignore")
        pos += alen
    return out


def smb_probe(ip, port=445, timeout=2.0):
    """SMB2 探测：返回机器名/域名/方言/签名要求（NTLMSSP 挑战报文）。"""
    out = {"computer": "", "domain": "", "dns_computer": "", "dns_domain": "",
           "dialect": "", "signing_required": False, "os": "", "error": ""}
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, port))
            sock.sendall(_smb2_negotiate_request())
            neg = _recv_nbss(sock)
            if neg[:4] != b"\xfeSMB":
                out["error"] = "非 SMB2 应答（可能是 SMB1-only 设备）"
                return out
            secmode = struct.unpack("<H", neg[66:68])[0]
            dialect = struct.unpack("<H", neg[68:70])[0]
            out["signing_required"] = bool(secmode & 0x02)
            out["dialect"] = _SMB_DIALECTS.get(dialect, "0x%04x" % dialect)
            sock.sendall(_smb2_session_setup_request(1, _ntlm_negotiate_message()))
            sess = _recv_nbss(sock)
            chal = _parse_ntlm_challenge(sess)
            if chal:
                out["computer"] = (chal.get("nb_computer")
                                   or chal.get("dns_computer")
                                   or chal.get("target", ""))
                out["domain"] = chal.get("nb_domain") or chal.get("dns_domain", "")
                out["dns_computer"] = chal.get("dns_computer", "")
                out["dns_domain"] = chal.get("dns_domain", "")
                out["os"] = "Windows/兼容栈 (%s%s)" % (
                    out["dialect"],
                    "，签名必须" if out["signing_required"] else "")
            else:
                out["error"] = "应答中无 NTLMSSP 挑战"
        finally:
            sock.close()
    except Exception as exc:
        out["error"] = str(exc)
    return out


def deep_scan(ip, ttl=None, timeout_ms=600, port_start=1, port_end=65535,
              port_timeout=DEFAULT_PORT_TIMEOUT, port_workers=DEFAULT_PORT_WORKERS,
              snmp_community="public", snmp_timeout=0.8, do_ports=True,
              do_smb=False, cancel_event=None, progress=None):
    """单个存活主机的深度探测，返回 dict。do_smb=True 时附带 SMB 探测。"""
    info = {"ip": ip, "os": guess_os(ttl), "ttl": ttl, "hostname": "",
            "vendor": "", "sysdescr": "", "ports": [], "error": ""}
    info["hostname"] = reverse_hostname(ip)
    try:
        desc = _snmp_get(ip, _OID_SYSDESCR, snmp_community, snmp_timeout)
        info["sysdescr"] = desc
        info["vendor"] = guess_vendor(desc)
    except Exception:
        pass
    if not info["hostname"]:
        # 网络设备常没有 PTR/NetBIOS，SNMP sysName 是名字的可靠来源
        try:
            info["hostname"] = _snmp_get(ip, _OID_SYSNAME,
                                         snmp_community, snmp_timeout)
        except Exception:
            pass
    if do_smb:
        try:
            smb = smb_probe(ip)
            info["smb"] = smb
            if not info["hostname"] and smb.get("computer"):
                info["hostname"] = smb["computer"]
        except Exception as exc:
            info["smb"] = {"error": str(exc)}
    if do_ports:
        try:
            info["ports"] = scan_ports(ip, port_start, port_end,
                                       port_timeout, port_workers,
                                       cancel_event, progress)
        except Exception as exc:
            info["error"] = "端口扫描失败：%s" % exc
    return info
