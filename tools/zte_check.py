# -*- coding: utf-8 -*-
"""中兴交换机合规检查（收敛 checkConfig.py）。

检查接口描述规范（启用接口须有 dT:/uT:/pT: 描述，未启用须 NO_USE）
与 SNMP 配置（团体字 + ACL 2333），输出检查报告 Excel。
"""
from core.tool_base import BaseTool, ParamSpec

# 关注的接口类型
_IFACE_TYPES = ("xxvgei", "cgei", "mgmt_eth", "smartgroup", "vlan", "loopback")


class ZteCheckTool(BaseTool):
    id = "zte_check"
    name = "中兴交换机合规检查"
    version = "1.0.0"
    category = "检查类"
    wip = True  # 功能还在开发中
    description = "检查中兴交换机接口描述规范与 SNMP 配置合规性"

    params = [
        ParamSpec(key="devices", label="设备清单", type="device_list", required=True,
                  ext=".xlsx;.csv;.txt"),
        ParamSpec(key="concurrency", label="并发数", type="int", default=10, min=1, max=50),
        ParamSpec(key="timeout", label="超时(秒)", type="int", default=30, min=5, max=300),
    ]

    # 设备清单跑完必须有行；0 行说明一台都没处理 → 判失败
    empty_result_ok = False

    # 「检查结果」是业务结论（PASS/WARNING/FAIL），与框架保留列「状态」
    # 分开：以前共用「状态」列，框架会把 PASS/FAIL 覆盖成「成功」
    result_columns = ["IP", "设备名", "检查项", "检查结果", "详情", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        devices = ctx.load_devices(params.get("devices"))
        if not devices:
            emit("done", {"summary": {"total": 0}})
            return

        concurrency = int(params.get("concurrency", 10))
        timeout = int(params.get("timeout", 30))

        def worker(dev):
            rows = []
            with ctx.open_session(dev, timeout=timeout) as session:
                brief = session.send("show interface brief", timeout=timeout)
                snmp = session.send("show running-config | include snmp", timeout=timeout)

            # 接口描述检查：逐接口明细全部输出（框架支持多行返回），
            # 以前明细生成后被汇总行丢弃，用户定位不到问题接口
            ifaces = self._check_interfaces(brief)
            if not ifaces:
                rows.append([dev.ip, dev.hostname, "接口描述", "FAIL",
                             "未从 show interface brief 解析到任何关注接口，"
                             "回显格式可能不匹配", "", ""])
            for iface in ifaces:
                rows.append([dev.ip, dev.hostname, "接口:%s" % iface["name"],
                             iface["status"], iface.get("message", ""), "", ""])
            # SNMP 检查
            s = self._check_snmp(snmp)
            rows.append([dev.ip, dev.hostname, "SNMP配置", s["status"],
                         "; ".join(s["details"]), "", ""])
            # 汇总行放最后，detail 点名失败/警告的检查项
            rows.append(self._summarize(dev, rows))
            return rows

        ctx.log("开始检查：%d 台设备" % len(devices))
        ctx.run_parallel(devices, worker, result_columns=self.result_columns,
                         max_workers=concurrency)
        emit("done", {"summary": {"total": len(devices)}})

    def _summarize(self, dev, rows):
        fails = [r for r in rows if r[3] == "FAIL"]
        warns = [r for r in rows if r[3] == "WARNING"]
        status = "FAIL" if fails else ("WARNING" if warns else "PASS")
        detail = "%d 失败 / %d 警告" % (len(fails), len(warns))
        bad = [r[2] for r in fails + warns]
        if bad:
            detail += "；问题项：" + "、".join(bad)
        return [dev.ip, dev.hostname, "汇总", status, detail, "", ""]

    @staticmethod
    def _check_interfaces(output):
        results = []
        for line in (output or "").split("\n"):
            # 按空白切「前 4 列 + 剩余全部作描述」。
            # 不能再用 r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.+)"：那个正则要求描述
            # 至少 1 个字符，而「启用接口没写描述」往往是整行只剩 4 列（设备不回
            # 尾随空格、或采集侧 rstrip 过），会整行不匹配被静默跳过，既不
            # PASS 也不 FAIL。而这恰恰是合规检查最该抓的场景，漏了等于白查。
            parts = line.split(None, 4)
            if len(parts) < 4:
                continue
            if_name, admin, oper, speed = parts[0], parts[1], parts[2], parts[3]
            desc = parts[4] if len(parts) > 4 else ""
            if not any(p in if_name for p in _IFACE_TYPES):
                continue
            result = {"name": if_name, "status": "PASS"}
            if admin.upper() == "UP" and oper.upper() == "UP":
                d = desc.strip()
                if not d or d in ("", "NO_USE"):
                    result["status"] = "FAIL"
                    result["message"] = "启用接口未配置有效描述"
                elif not d.startswith(("dT:", "uT:", "pT:")):
                    result["status"] = "FAIL"
                    result["message"] = "接口描述格式不符合规范"
            elif admin.upper() == "DOWN":
                if desc.strip() != "NO_USE":
                    result["status"] = "WARNING"
                    result["message"] = "未启用接口建议配置 NO_USE"
            results.append(result)
        return results

    @staticmethod
    def _check_snmp(output):
        result = {"status": "FAIL", "details": []}
        acl_found = community_found = community_with_acl = False
        for raw in (output or "").split("\n"):
            line = raw.strip()
            if "snmp-server access-list ipv4 2333" in line:
                acl_found = True
                result["details"].append("找到 ACL 2333")
            if "snmp-server community" in line:
                community_found = True
                if "2333" in line:
                    community_with_acl = True
                    result["details"].append("团体字已调用 ACL 2333")
                else:
                    result["details"].append("团体字未调用 ACL 2333")
        if community_found and acl_found and community_with_acl:
            result["status"] = "PASS"
        elif community_found and not community_with_acl:
            result["status"] = "WARNING"
            result["details"].append("团体字未正确调用 ACL 2333")
        else:
            result["details"].append("SNMP 配置不完整")
        return result
