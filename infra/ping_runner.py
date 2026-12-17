# -*- coding: utf-8 -*-
"""批量 Ping 的解析与引擎层（FR-205）。

职责：
- PingTarget / PingResult 数据类
- parse_targets：单主机/多主机/网段/设备清单 → 去重后的目标列表
- BasePingEngine / SystemPingEngine / PythonPingEngine：双引擎统一接口
- build_engine：按名称构造引擎（降级决策在 tools/ping_check.py）

线程模型：本模块只做纯计算与子进程调用，不碰任何 Tk 控件。
Python 3.8 兼容：类型注解一律 typing，禁止 list[...] / int | None。
"""
import ipaddress
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple

from core.errors import DependencyMissing

# 硬约束（FR-205 §3）
MAX_TARGETS_NORMAL = 254
MAX_TARGETS_CONTINUOUS = 20
MAX_IPV6_PREFIX = 120       # IPv6 CIDR 展开上限 /120（256 地址）

# 系统 ping 输出解析：中英文都认。
# 只解析逐包 RTT，发包/收包/丢包一律由我们自己按包计数（sent=实际调用数，
# received=解析到的 RTT 数），回显里的 "Sent = N / Received = M" 只在一次多包
# 调用时才有参考价值，而现在已经统一逐包调用，再解析它反而会把 sent 覆盖成 1。
_RE_RTT = re.compile(r"(?:时间|time)\s*([=<])\s*([\d.]+)\s*ms", re.I)
# 错误回复行（网关代答/超时/TTL 过期）不算收到回包，哪怕行里带时间字样
_RE_ERROR_LINE = re.compile(
    r"无法访问|请求超时|传输失败|过期|unreachable|timed out|"
    r"expired|general failure|transmit failed", re.I)


def parse_ping_rtts(text):
    """从系统 ping 输出里提取逐包 RTT(ms) 列表（中英文 Windows 都认）。

    「时间<1ms」记 0.5ms（本机/同网段常见，记 1 会把平均延迟抬高，
    记 0 又像没测到）；错误回复行不计入收包。
    """
    rtts = []
    for line in str(text or "").splitlines():
        if _RE_ERROR_LINE.search(line):
            continue
        m = _RE_RTT.search(line)
        if not m:
            continue
        value = float(m.group(2))
        if m.group(1) == "<" and value <= 1:
            value = 0.5
        rtts.append(max(0.0, value))  # 延迟不可能为负，异常值钳 0
    return rtts


@dataclass
class PingTarget:
    raw: str = ""
    ip: str = ""
    version: int = 4
    hostname: str = ""
    device_name: str = ""
    resolve_error: str = ""     # 非空 = DNS 解析失败，仍要出结果行

    @property
    def label(self):
        return self.device_name or self.hostname or self.ip or self.raw

    @property
    def key(self):
        """图表/结果字典的键：未解析目标没有 ip，用原始输入区分。"""
        return self.ip or ("unresolved:" + (self.raw or self.label).lower())


@dataclass
class PingResult:
    target: PingTarget
    engine: str = ""
    sent: int = 0
    received: int = 0
    loss_pct: float = 0.0
    rtt_min: Optional[float] = None
    rtt_avg: Optional[float] = None
    rtt_max: Optional[float] = None
    jitter: Optional[float] = None
    verdict: str = ""
    fail_reason: str = ""
    elapsed_ms: int = 0
    series: List[Tuple[int, float]] = field(default_factory=list)
    raw_text: str = ""


def _resolve_host(host, attempts=3):
    """DNS 解析，返回 (ip, version)；失败返回 (None, 0)。"""
    last = None
    for _ in range(max(1, int(attempts))):
        try:
            info = socket.getaddrinfo(host, None)
            for family, _, _, _, sockaddr in info:
                if family == socket.AF_INET:
                    return sockaddr[0], 4
                if family == socket.AF_INET6:
                    return sockaddr[0], 6
            if info:
                return info[0][4][0], 4
        except Exception as exc:
            last = exc
        time.sleep(0.05)
    return None, 0


def _make_target(raw, dns_attempts=3, device_name=""):
    raw = str(raw or "").strip()
    if not raw:
        return None
    try:
        addr = ipaddress.ip_address(raw)
        return PingTarget(raw=raw, ip=str(addr), version=addr.version,
                          device_name=device_name)
    except ValueError:
        pass
    ip, ver = _resolve_host(raw, dns_attempts)
    if not ip:
        # 解析失败也保留目标：以前直接丢掉，单主机填错域名时
        # 任务只报「没有可检测的目标」，结果表一行都没有
        return PingTarget(raw=raw, ip="", version=0, hostname=raw,
                          device_name=device_name,
                          resolve_error="DNS 解析失败：%s" % raw)
    return PingTarget(raw=raw, ip=ip, version=ver, hostname=raw,
                      device_name=device_name)


def _expand_cidr(text, dns_attempts=3):
    """展开 CIDR / 起止 IP → PingTarget 列表；超限抛 ValueError。"""
    text = str(text or "").strip()
    if not text:
        return []
    hosts = []
    if "-" in text:
        start_s, end_s = [s.strip() for s in text.split("-", 1)]
        try:
            start = ipaddress.ip_address(start_s)
            end = ipaddress.ip_address(end_s)
        except ValueError as exc:
            raise ValueError("起止 IP 格式非法：%s" % exc)
        if start.version != end.version:
            raise ValueError("起止 IP 必须同为 IPv4 或同为 IPv6")
        if int(start) > int(end):
            raise ValueError("起始 IP 不能大于结束 IP")
        count = int(end) - int(start) + 1
        upper = MAX_TARGETS_NORMAL
        if count > upper:
            raise ValueError("网段展开 %d 个地址，超过上限 %d" % (count, upper))
        for n in range(int(start), int(end) + 1):
            addr = ipaddress.ip_address(n) if start.version == 4 else ipaddress.IPv6Address(n)
            hosts.append(PingTarget(raw=str(addr), ip=str(addr), version=addr.version))
        return hosts

    net = ipaddress.ip_network(text, strict=False)
    if net.version == 6 and net.prefixlen < MAX_IPV6_PREFIX:
        raise ValueError("IPv6 网段最多展开到 /%d（当前 /%d）"
                         % (MAX_IPV6_PREFIX, net.prefixlen))
    count = net.num_addresses
    if count > MAX_TARGETS_NORMAL:
        raise ValueError("网段展开 %d 个地址，超过上限 %d" % (count, MAX_TARGETS_NORMAL))
    # IPv4 去掉网络号/广播地址（/31 /32 除外）；IPv6 全部地址可 ping，
    # 不用 hosts()，它会额外排除子网路由地址（如 /126 的 ::0），
    # 导致 /126 只出 3 个目标，与"展开 2^n 个地址"的口径不符。
    if net.version == 4 and net.prefixlen < 31:
        iterable = net.hosts()
    else:
        iterable = net
    for addr in iterable:
        hosts.append(PingTarget(raw=str(addr), ip=str(addr), version=addr.version))
    return hosts


def parse_targets(params, load_devices=None, warn=None):
    """按 target_mode 解析目标，返回去重后的 PingTarget 列表。

    load_devices: callable(path) -> List[Device]（设备清单模式，由 ctx 注入）
    warn: callable(msg)（DNS 失败等告警，由工具注入）
    """
    mode = str(params.get("target_mode") or "单主机")
    dns_attempts = int(params.get("dns_attempts", 3) or 3)
    out = []
    seen = set()
    dup = 0

    def add(target):
        if target is None:
            return
        key = target.key
        if key in seen:
            return
        seen.add(key)
        out.append(target)

    if mode == "单主机":
        t = _make_target(params.get("single_target"), dns_attempts)
        if t is not None and t.resolve_error and warn:
            warn(t.resolve_error)
        add(t)
    elif mode == "多主机":
        raw = str(params.get("multi_targets") or "")
        parts = re.split(r"[,;\s]+", raw)
        for part in parts:
            if not part.strip():
                continue
            t = _make_target(part, dns_attempts)
            if t is None:
                continue
            if t.resolve_error and warn:
                warn(t.resolve_error)
            if t.key in seen:
                dup += 1
            add(t)
    elif mode == "网段":
        hosts = _expand_cidr(params.get("cidr"), dns_attempts)
        for h in hosts:
            add(h)
    elif mode == "设备清单":
        path = str(params.get("devices") or "").strip()
        if not path:
            raise ValueError("设备清单模式必须选择清单文件")
        if load_devices is None:
            raise ValueError("设备清单加载器未注入")
        for dev in load_devices(path):
            ip = getattr(dev, "ip", "") or ""
            if not ip:
                continue
            t = _make_target(ip, dns_attempts, device_name=getattr(dev, "hostname", "") or "")
            if t is None:
                continue
            if t.resolve_error and warn:
                warn("设备清单目标解析失败：%s" % ip)
            add(t)
    else:
        raise ValueError("未知输入模式：%s" % mode)

    if dup and warn:
        warn("已忽略 %d 个重复目标" % dup)
    return out


def _round1(v):
    return None if v is None else round(float(v), 1)


def summarize(result, series):
    """按 series [(seq, rtt_ms)] 回填统计口径（FR-205 §5.3）。"""
    # 统计回填前统一钳非负：负延迟/负抖动/负丢包进不了结果表和图表
    clean = [(max(0, int(seq)), max(0.0, float(r)))
             for seq, r in series if r is not None and float(r) == float(r)]
    rtts = [r for _, r in clean]
    result.series = clean
    result.received = len(rtts)
    result.sent = max(result.sent, result.received)
    if rtts:
        result.rtt_min = _round1(min(rtts))
        result.rtt_max = _round1(max(rtts))
        result.rtt_avg = _round1(sum(rtts) / len(rtts))
        diffs = [abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))]
        result.jitter = _round1(sum(diffs) / len(diffs)) if diffs else 0.0
    else:
        result.rtt_min = result.rtt_avg = result.rtt_max = None
        result.jitter = 0.0
    result.loss_pct = _round1(min(100.0, max(0.0,
        (result.sent - result.received) * 100.0 / result.sent))) if result.sent else 0.0
    result.verdict = _verdict(result)


class BasePingEngine(object):
    name = ""

    def check_available(self):
        """构造后、任务启动前的依赖预检。

        只靠构造时抛异常不够：pythonping 的 import 原先在 probe() 里，
        构造永远成功，于是上层的"首选不可用→降级"分支根本不触发，
        选了 pythonping 的机器没装包时整个任务 FAILED。
        """
        return True

    def probe(self, target, params, cancel_event, on_packet=None):
        """对单个目标执行 ping → PingResult。异常向外抛，由 run_parallel 归类。"""
        raise NotImplementedError


class SystemPingEngine(BasePingEngine):
    name = "系统ping"

    def check_available(self):
        # 以前恒 True：ping.exe 缺失时降级分支不触发，
        # 每个目标都抛 DependencyMissing，结果全是框架兜底行
        return shutil.which("ping") is not None

    def _command(self, target, params, count):
        size = str(int(params.get("packet_size", 64)))
        ttl = str(int(params.get("ttl", 255)))
        timeout_ms = int(params.get("timeout_ms", 500))
        if sys.platform.startswith("win"):
            cmd = ["ping"]
            if target.version == 6:
                cmd.append("-6")
            cmd.extend(["-n", str(count), "-l", size, "-i", ttl,
                        "-w", str(timeout_ms), target.ip])
            return cmd
        # Linux 开发/测试环境参数完全不同（-n 是不解析主机名）：
        # 照搬 Windows 参数在 Linux 上 ping 直接报错或挂住
        cmd = ["ping"]
        if target.version == 6:
            cmd.append("-6")
        cmd.extend(["-c", str(count), "-s", size, "-t", ttl,
                    "-W", str(max(1, int(round(timeout_ms / 1000.0)))),
                    target.ip])
        return cmd

    def probe(self, target, params, cancel_event, on_packet=None):
        start = time.time()
        run_mode = str(params.get("run_mode") or "指定包数")
        interval = max(0.1, int(params.get("interval_ms", 1500)) / 1000.0)
        if run_mode == "持续ping":
            # 持续模式按"时长 ÷ 间隔"算发包数：60s / 1.5s ≈ 40 包（AC-07），
            # 不是把 duration_sec 直接当包数（那样 60s 只发 60 包且间隔 1s）
            duration = max(1, int(params.get("duration_sec", 60)))
            calls = max(1, int(duration / interval) + 1)
        else:
            calls = max(1, int(params.get("packet_count", 4)))

        # 一律一包一次调用（不再 -n N 一次打完）：
        # 一次打 N 包时子进程要等 N 个包全回完才退出，输出整段才被解析，
        # 于是 N 个 RTT 是同一瞬间到达的，图表在任务结束前拿不到任何点，
        # 用户看到的就是"指定包数只有结束才出图"。逐包调用才能边收包边刷新，
        # 顺带让 interval_ms 真正生效（一次多包时 Windows ping 固定 1s 间隔）。
        per_call = 1

        series = []
        seq = 0
        whole_text = []
        actual_calls = 0        # deadline 可能提前终止，用实际执行数算 sent
        total_deadline = start + (duration if run_mode == "持续ping" else 3600)
        for idx in range(calls):
            if cancel_event is not None and cancel_event.is_set():
                break
            if run_mode == "持续ping" and time.time() >= total_deadline:
                break
            actual_calls += 1
            cmd = self._command(target, params, per_call)
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                try:
                    out, _ = proc.communicate(
                        timeout=max(2, per_call * (int(params.get("timeout_ms", 500)) / 1000.0) + 5))
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, _ = proc.communicate()
            except FileNotFoundError as exc:
                raise DependencyMissing("系统 ping 命令不可用：%s" % exc)
            except OSError as exc:
                raise DependencyMissing("系统 ping 执行失败：%s" % exc)

            from core.textio import decode_bytes
            text = decode_bytes(out)
            whole_text.append(text)
            # seq 用发包序号（不是收包计数）：丢包时图表 x 轴留出空缺，
            # 以前只在收到时编号，丢了几个包曲线上完全看不出来。
            # 丢包也回调 on_packet(seq, None)，上层据此统计发/收进度。
            seq = idx + 1
            rtts = parse_ping_rtts(text)
            if rtts:
                rtt = rtts[0]
                series.append((seq, rtt))
                if on_packet:
                    on_packet(seq, rtt)
            elif on_packet:
                on_packet(seq, None)
            # 最后一包不用再等，其余按 interval 等；分段 sleep 以便及时响应取消
            if idx < calls - 1:
                wait_until = min(time.time() + interval, total_deadline)
                while time.time() < wait_until:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    time.sleep(min(0.2, max(0.0, wait_until - time.time())))

        result = PingResult(target=target, engine=self.name,
                            sent=per_call * actual_calls,
                            elapsed_ms=int((time.time() - start) * 1000),
                            raw_text="\n".join(whole_text))
        summarize(result, series)
        return result


class PythonPingEngine(BasePingEngine):
    name = "pythonping"

    def check_available(self):
        try:
            import pythonping  # noqa: F401
            return True
        except ImportError:
            return False

    def probe(self, target, params, cancel_event, on_packet=None):
        try:
            from pythonping import ping
        except ImportError as exc:
            raise DependencyMissing("未安装 pythonping：%s" % exc)

        start = time.time()
        run_mode = str(params.get("run_mode") or "指定包数")
        interval = int(params.get("interval_ms", 1500)) / 1000.0
        if run_mode == "持续ping":
            duration = max(1, int(params.get("duration_sec", 60)))
            count = max(1, int(duration / interval) + 1)
        else:
            count = int(params.get("packet_count", 4))
        size = int(params.get("packet_size", 64))
        timeout = int(params.get("timeout_ms", 500)) / 1000.0
        series = []
        seq = 0
        for _ in range(max(1, count)):
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                reply = ping(target.ip, count=1, size=size, timeout=timeout,
                             interval=interval, verbose=False)
            except Exception as exc:
                raise RuntimeError("pythonping 执行失败：%s" % exc)
            seq += 1
            rtt = None
            for item in getattr(reply, "responses", []):
                # 超时响应也可能带 time_elapsed（约等于超时时长），
                # 不看 success 会把丢包误计成收到、延迟还特别大
                if getattr(item, "success", True) is False:
                    continue
                ts = getattr(item, "time_elapsed", None)
                if ts is not None:
                    rtt = max(0.0, float(ts) * 1000.0)
                    break
            if rtt is not None:
                series.append((seq, rtt))
            if on_packet:
                on_packet(seq, rtt)
            # count=1 时 pythonping 的 interval 不生效，逐包之间自己等，
            # 否则持续模式变成突发连发、间隔参数形同虚设
            if seq < max(1, count):
                wait_until = time.time() + interval
                while time.time() < wait_until:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    time.sleep(min(0.2, max(0.0, wait_until - time.time())))

        result = PingResult(target=target, engine=self.name, sent=seq,
                            elapsed_ms=int((time.time() - start) * 1000))
        summarize(result, series)
        result.verdict = _verdict(result)
        return result


def _verdict(result):
    if result.sent == 0:
        return "解析失败"
    if result.received == 0:
        return "不可达"
    if result.loss_pct > 0:
        return "部分丢包"
    return "可达"


def build_engine(name):
    """按名称构造引擎；未知名称抛 DependencyMissing（由工具做降级）。"""
    key = str(name or "").strip()
    if key in ("系统ping", "system", ""):
        return SystemPingEngine()
    if key in ("pythonping", "Pythonping"):
        return PythonPingEngine()
    raise DependencyMissing("未知 Ping 引擎：%s" % name)
