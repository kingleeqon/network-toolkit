# -*- coding: utf-8 -*-
"""接口描述采集（收敛 addInterfacesDes.py）。

登录设备采集接口描述（display/show interface description），解析聚合接口描述，
导出结果。复用框架连接层与并发能力。

第二批完善：
- 命令表补齐 cisco / dipu，与 vendor_profiles 的 7 家厂商对齐；
- 未知厂商不再静默回退华为命令，明确失败并说明原因
  （回退命令发到异厂商设备上只会得到错误回显或空结果，还报成功）；
- 解析支持无 pT:/uT:/dT: 前缀的自由文本描述（思科
  show interfaces description 的 Description 列就是自由文本），
  并跳过 PHY/Protocol 状态列；同一接口重复出现时去重。
注意：cisco/dipu 的命令与回显格式未经现场样本校准，解析按通用
「接口名 + 状态列 + 描述」形态保守处理，现场如有差异需回填样本。
"""
import re

from core.tool_base import BaseTool, ParamSpec
from infra.connector import run_e1000
from infra.vendor_profiles import get_e1000, match_vendor

# 各厂商「接口描述」命令（key 为 match_vendor 归一后的标准厂商 key）
# 取值对齐原 addInterfaceDes 脚本：烽火用 show interface（与 CRC 采集的
# show interface verbose 不同，属正常，两个工具用途不同）。
# cisco 用 IOS 标准的 show interfaces description；dipu 无专用描述命令，
# 用其接口命令 show interface（与 vendor_profiles 的 interface 命令一致），
# 描述从回显行内提取——两家均待现场样本校准。
_DESC_CMDS = {
    "huawei": "display interface description",
    "h3c": "display interface description",
    "ruijie": "show interfaces description",
    "zte": "show interface description",
    "fiberhome": "show interface",
    "cisco": "show interfaces description",
    "dipu": "show interface",
}

# 聚合接口名模式（大小写不敏感：smartgroup/SmartGroup、port-channel 等）
_AGG_PATTERN = (
    r"\b(Eth-Trunk\d+|Port-Group\d+|Agg\d+|AggregatePort\d+|AE\d+"
    r"|smartgroup\d+|Port-channel\d+|Bridge-Aggregation\d+"
    r"|Route-Aggregation\d+)\b"
)
# 描述模式：pT:/uT:/dT: 后跟内容（现场规范前缀，优先识别）
_DESC_PATTERN = r"(pT[:|-]|uT[:|-]|dT[:|-])(.*?)$"
# 状态列词：接口名后常见的 PHY/Protocol 状态，自由文本描述前要跳过
_STATUS_WORDS = {
    "up", "down", "admin", "administratively", "*down", "up/down",
    "down/down", "up/up", "admin-down", "shutdown", "(s)", "s",
}
# 无描述占位值（与 vendor_parser._DESC_PLACEHOLDERS 口径一致）
_PLACEHOLDERS = {"NO_USE", "NONE", "NULL", "-", "--", "/", ""}


def _free_text_desc(remaining):
    """从接口名之后的剩余文本里提取自由文本描述。

    跳过开头的状态列（up/down/admin 等），其余整体作描述；
    占位值返回空串。描述含空格时保留全量，不截断。
    """
    tokens = remaining.split()
    while tokens and tokens[0].lower().strip("*") in _STATUS_WORDS:
        tokens.pop(0)
    desc = " ".join(tokens).strip()
    if desc.upper() in _PLACEHOLDERS:
        return ""
    return desc


class IfaceDescTool(BaseTool):
    id = "iface_desc"
    name = "接口描述采集"
    version = "1.1.0"
    category = "采集分析类"
    description = "批量采集设备接口描述（聚合口），导出 Excel"

    params = [
        ParamSpec(key="devices", label="设备清单", type="device_list", required=True,
                  ext=".xlsx;.csv;.txt"),
        ParamSpec(key="concurrency", label="并发数", type="int", default=10, min=1, max=50),
        ParamSpec(key="timeout", label="超时(秒)", type="int", default=30, min=5, max=300),
    ]

    # 设备清单跑完必须有行；0 行说明一台都没处理 → 判失败
    empty_result_ok = False

    result_columns = ["设备名", "IP", "本地接口", "接口描述", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        devices = ctx.load_devices(params.get("devices"))
        if not devices:
            emit("done", {"summary": {"total": 0}})
            return

        concurrency = int(params.get("concurrency", 10))
        timeout = int(params.get("timeout", 30))

        def worker(dev):
            # 先归一厂商再查命令：清单里写「华为/锐捷/ruijie_os」都能命中
            key = match_vendor(dev.vendor)
            cmd = _DESC_CMDS.get(key)
            if not cmd:
                # 未知厂商明确失败：不再回退华为命令硬发，
                # 否则异厂商设备回显错误/为空却报成功，数据不可信
                raise ValueError(
                    "厂商「%s」未收录接口描述命令，无法采集；"
                    "请核对设备清单厂商列（支持：%s）"
                    % (dev.vendor or "(空)", "/".join(sorted(_DESC_CMDS))))
            with ctx.open_session(dev, timeout=timeout) as session:
                if get_e1000(dev.ip):
                    # 华为 E1000 的 screen-length 0 temporary 不生效，
                    # 不走进 vty 那套会被分页截断（现场脚本同样特殊处理）
                    text = run_e1000(session, cmd, timeout)
                else:
                    text = session.send(cmd, timeout=timeout)
            return self._parse(text, dev)

        def row_worker(dev):
            # 一台设备多个聚合接口就返回多行（框架 run_parallel 支持多行）
            parsed = worker(dev)
            if not parsed:
                from core.message import ItemStatus
                return ([[dev.hostname, dev.ip, "", "未解析到聚合接口描述", "", ""]],
                        ItemStatus.PARTIAL_OK)
            return [[dev.hostname, dev.ip, iface, desc, "", ""]
                    for iface, desc in parsed]

        ctx.log("开始采集接口描述：%d 台设备" % len(devices))
        ctx.run_parallel(devices, row_worker, result_columns=self.result_columns,
                         max_workers=concurrency)
        emit("done", {"summary": {"total": len(devices)}})

    @staticmethod
    def _parse(output, dev):
        """解析聚合接口描述，返回 [(接口名, 描述), ...]，按出现顺序去重。

        优先认 pT:/uT:/dT: 规范前缀（描述保留全量含空格）；
        无前缀时按自由文本提取（跳过状态列），占位值不收录。
        同一接口多行出现（如回显分页重复）只保留第一条非空描述。
        """
        results = []
        seen = set()
        for line in (output or "").split("\n"):
            m = re.search(_AGG_PATTERN, line, re.IGNORECASE)
            if not m:
                continue
            interface = m.group(1)
            remaining = line[m.end():].strip()
            d = re.search(_DESC_PATTERN, remaining)
            if d:
                body = d.group(2).strip()
                desc = "%s%s" % (d.group(1), body) if body else ""
                if body.upper() in _PLACEHOLDERS:
                    desc = ""
            else:
                desc = _free_text_desc(remaining)
            if not desc:
                continue
            key = interface.lower()
            if key in seen:
                continue
            seen.add(key)
            results.append((interface, desc))
        return results
