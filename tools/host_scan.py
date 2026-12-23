# -*- coding: utf-8 -*-
"""网段内存活 IP 扫描工具。

- 输入扫描范围（CIDR / 起止 / 单 IP，可混合，最多 256 个），并发 ping
- 「存活扫描」标签页显示 16×16 单元格：存活绿 / 离线红
- 点击存活格由主窗口发起深度扫描（OS / SNMP 厂商 / 主机名 / TCP 全端口），
  结果通过 hostscan 消息回传显示
"""
from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from core.message import ItemStatus, MsgType
from infra import host_scan as hs


class HostScanTool(BaseTool):
    id = "host_scan"
    name = "网段存活IP扫描"
    version = "1.0.0"
    category = "检测类"
    description = "扫描指定范围（网段/起止/单IP）的存活 IP（格子可视化），点击存活主机深度扫描 OS/厂商/全端口"
    output_tabs = ["hostscan", "result", "log", "summary"]
    show_kpi = False
    device_list_no_credential = True

    params = [
        ParamSpec(key="network", label="扫描范围", type="text", required=True,
                  default="192.168.1.0/24",
                  placeholder="192.168.1.0/24 或 192.168.1.10-50 或 10.0.0.1",
                  help="支持 CIDR（192.168.1.0/24，自动跳过 .0 网络号/.255 "
                       "广播号，实扫 254 个）、起止范围（192.168.1.10-50 "
                       "或 192.168.1.10-192.168.1.50）、单 IP；"
                       "多个条目用逗号/空格/换行混合，自动去重，合计最多 256 个"),
        ParamSpec(key="timeout_ms", label="Ping超时(ms)", type="int",
                  default=600, min=100, max=3000,
                  help="单个 IP 的 ping 等待时间"),
        ParamSpec(key="concurrency", label="并发数", type="int",
                  default=64, min=1, max=256),
        ParamSpec(key="ttl", label="TTL", type="int", default=255, min=1, max=255),
    ]

    result_columns = ["IP", "状态", "RTT(ms)", "TTL", "OS推测", "主机名", "耗时(ms)"]

    empty_result_ok = True

    @staticmethod
    def _row(ip, alive, rtt, ttl, name=""):
        return [ip, "存活" if alive else "离线",
                round(float(rtt), 1) if rtt is not None else "-",
                ttl if ttl is not None else "-",
                hs.guess_os(ttl) if alive else "-",
                name or "-", ""]

    def run(self, params, ctx, emit):
        try:
            ips = hs.parse_network(params.get("network"))
        except ValueError as exc:
            raise ConfigError("扫描范围参数非法：%s" % exc)
        ctx.log("开始网段存活扫描：%d 个 IP" % len(ips))

        # 先投递目标列表（UI 建 16×16 网格）
        emit("hostscan", {"action": "targets", "ips": ips})

        alive_count = [0]
        dead_count = [0]

        def on_one(ip, alive, rtt, ttl, name=""):
            if alive:
                alive_count[0] += 1
            else:
                dead_count[0] += 1
            emit("hostscan", {"action": "cell", "ip": ip, "alive": alive,
                              "rtt": rtt, "ttl": ttl, "name": name})
            emit("result", {"row": self._row(ip, alive, rtt, ttl, name),
                            "status": ItemStatus.OK if alive else ItemStatus.SKIPPED})

        results = hs.alive_scan(
            ips,
            timeout_ms=int(params.get("timeout_ms", 600) or 600),
            ttl=int(params.get("ttl", 255) or 255),
            concurrency=int(params.get("concurrency", 64) or 64),
            cancel_event=ctx.cancel_event,
            on_one=on_one,
            resolve_names=True,
            progress=lambda done, total: ctx.emit(
                MsgType.PROGRESS, {"current": done, "total": total,
                                   "item": "存活扫描"}))

        emit("hostscan", {"action": "summary",
                          "alive": alive_count[0], "dead": dead_count[0],
                          "total": len(ips)})
        if ctx.cancelled():
            ctx.log("扫描已取消：已扫 %d/%d，存活 %d / 离线 %d"
                    % (alive_count[0] + dead_count[0], len(ips),
                       alive_count[0], dead_count[0]), level="WARN")
        else:
            ctx.log("扫描完成：存活 %d / 离线 %d" % (alive_count[0], dead_count[0]))
        emit("done", {"summary": {"total": len(ips),
                                  "alive": alive_count[0],
                                  "dead": dead_count[0],
                                  "cancelled": ctx.cancelled()}})
