# -*- coding: utf-8 -*-
"""中兴交换机合规检查（收敛 checkConfig.py）。

检查接口描述规范（启用接口须有规范前缀描述，未启用须 NO_USE）
与 SNMP 配置（团体字 + ACL），输出检查报告。

第二批完善（规则参数化，不再写死现场值）：
- SNMP ACL 号、描述规范前缀、未启用标记、关注接口类型均可配；
- 接口状态组合全覆盖：UP/DOWN（启用未通）给警告、DOWN/UP 异常组合
  给警告，不再只查 UP/UP 与 DOWN；
- SNMP 补通用规则：弱团体字（public/private）警告、团体字未绑 ACL
  警告、仅 v3（无团体字）视为合规并注明；
- 解析不到接口明确 FAIL（第一批已做，保留）。
保守边界：不编造中兴专有命令，仍只用原有两条 show 命令；
brief 列格式假设（前 4 列）未经多型号样本校准，现场差异需回填。
"""
import re

from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec

# 默认关注的接口类型（可通过参数覆盖）
_DEFAULT_IFACE_TYPES = ("xxvgei", "cgei", "mgmt_eth", "smartgroup",
                        "vlan", "loopback")
_DEFAULT_PREFIXES = ("dT:", "uT:", "pT:")
_WEAK_COMMUNITIES = {"public", "private"}


def _split_csv(text, default):
    items = [x.strip() for x in str(text or "").replace("，", ",").split(",")]
    items = [x for x in items if x]
    return tuple(items) if items else tuple(default)


class ZteCheckTool(BaseTool):
    id = "zte_check"
    name = "中兴交换机合规检查"
    version = "1.1.0"
    category = "检查类"
    description = "检查中兴交换机接口描述规范与 SNMP 配置合规性"

    params = [
        ParamSpec(key="devices", label="设备清单", type="device_list", required=True,
                  ext=".xlsx;.csv;.txt"),
        ParamSpec(key="concurrency", label="并发数", type="int", default=10, min=1, max=50),
        ParamSpec(key="timeout", label="超时(秒)", type="int", default=30, min=5, max=300),
        ParamSpec(key="snmp_acl", label="SNMP ACL号", type="text", default="2333",
                  help="团体字应调用的 ACL 号（现场规范，默认 2333）"),
        ParamSpec(key="desc_prefixes", label="描述规范前缀", type="text",
                  default="dT:,uT:,pT:",
                  help="启用接口描述须以其一开头，逗号分隔"),
        ParamSpec(key="unused_desc", label="未启用标记", type="text",
                  default="NO_USE", help="未启用接口描述应为此标记"),
        ParamSpec(key="iface_types", label="关注接口类型", type="text",
                  default=",".join(_DEFAULT_IFACE_TYPES),
                  help="接口名包含其一即纳入检查，逗号分隔"),
        ParamSpec(key="check_snmp", label="检查SNMP", type="bool", default=True),
        ParamSpec(key="check_desc", label="检查接口描述", type="bool", default=True),
    ]

    empty_result_ok = False

    # 「检查结果」是业务结论（PASS/WARNING/FAIL），与框架保留列「状态」分开
    result_columns = ["IP", "设备名", "检查项", "检查结果", "详情", "状态", "失败原因"]

    def validate_params(self, params):
        acl = str(params.get("snmp_acl", "2333") or "").strip()
        if acl and not acl.isdigit():
            return "SNMP ACL号须为数字：%s" % acl
        if "desc_prefixes" in params and \
                not _split_csv(params.get("desc_prefixes"), ()):
            return "描述规范前缀不能为空"
        return ""

    def run(self, params, ctx, emit):
        err = self.validate_params(params)
        if err:
            raise ConfigError(err)
        devices = ctx.load_devices(params.get("devices"))
        if not devices:
            emit("done", {"summary": {"total": 0}})
            return

        concurrency = int(params.get("concurrency", 10))
        timeout = int(params.get("timeout", 30))
        acl = str(params.get("snmp_acl", "2333") or "2333").strip()
        prefixes = _split_csv(params.get("desc_prefixes"), _DEFAULT_PREFIXES)
        unused = str(params.get("unused_desc", "NO_USE") or "NO_USE").strip()
        iface_types = _split_csv(params.get("iface_types"), _DEFAULT_IFACE_TYPES)
        check_snmp = params.get("check_snmp", True)
        check_desc = params.get("check_desc", True)
        # CLI/bridge 传来的 bool 可能是字符串，统一归一
        if isinstance(check_snmp, str):
            check_snmp = check_snmp.strip().lower() not in ("false", "0", "no", "")
        if isinstance(check_desc, str):
            check_desc = check_desc.strip().lower() not in ("false", "0", "no", "")

        def worker(dev):
            rows = []
            with ctx.open_session(dev, timeout=timeout) as session:
                brief = session.send("show interface brief", timeout=timeout) \
                    if check_desc else ""
                snmp = session.send("show running-config | include snmp",
                                    timeout=timeout) if check_snmp else ""
            if check_desc:
                ifaces = self._check_interfaces(brief, prefixes, unused,
                                                 iface_types)
                if not ifaces:
                    rows.append([dev.ip, dev.hostname, "接口描述", "FAIL",
                                 "未从 show interface brief 解析到任何关注接口，"
                                 "回显格式可能不匹配", "", ""])
                for iface in ifaces:
                    rows.append([dev.ip, dev.hostname, "接口:%s" % iface["name"],
                                 iface["status"], iface.get("message", ""), "", ""])
            if check_snmp:
                s = self._check_snmp(snmp, acl)
                rows.append([dev.ip, dev.hostname, "SNMP配置", s["status"],
                             "; ".join(s["details"]), "", ""])
            if not rows:
                rows.append([dev.ip, dev.hostname, "汇总", "WARNING",
                             "接口描述与 SNMP 检查均已关闭，未执行任何检查",
                             "", ""])
                return rows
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
    def _check_interfaces(output, prefixes=_DEFAULT_PREFIXES, unused="NO_USE",
                          iface_types=_DEFAULT_IFACE_TYPES):
        results = []
        for line in (output or "").split("\n"):
            # 前 4 列 + 剩余全部作描述；无描述时整行只有 4 列也不能跳过
            parts = line.split(None, 4)
            if len(parts) < 4:
                continue
            if_name, admin, oper = parts[0], parts[1].upper(), parts[2].upper()
            desc = (parts[4] if len(parts) > 4 else "").strip()
            if not any(p in if_name for p in iface_types):
                continue
            result = {"name": if_name, "status": "PASS", "message": ""}
            if admin == "UP" and oper == "UP":
                if not desc or desc == unused:
                    result["status"] = "FAIL"
                    result["message"] = "启用接口未配置有效描述"
                elif not desc.startswith(tuple(prefixes)):
                    result["status"] = "FAIL"
                    result["message"] = "接口描述格式不符合规范（须以 %s 开头）" \
                                        % "/".join(prefixes)
            elif admin == "UP" and oper != "UP":
                # 启用但协议未通：可能是对端/链路问题，警告而非直接判描述不合格；
                # 描述规范仍顺带检查，两个问题都报
                msgs = ["接口已启用但协议未UP（oper=%s），请确认链路" % oper]
                if not desc or desc == unused:
                    msgs.append("且未配置有效描述")
                elif not desc.startswith(tuple(prefixes)):
                    msgs.append("且描述格式不符合规范")
                result["status"] = "WARNING"
                result["message"] = "；".join(msgs)
            elif admin == "DOWN" and oper == "UP":
                result["status"] = "WARNING"
                result["message"] = "管理状态DOWN但协议UP，状态组合异常，请核对回显"
            elif admin == "DOWN":
                if desc != unused:
                    result["status"] = "WARNING"
                    result["message"] = "未启用接口建议配置 %s" % unused
            else:
                result["status"] = "WARNING"
                result["message"] = "未知接口状态组合 admin=%s oper=%s" % (admin, oper)
            results.append(result)
        return results

    @staticmethod
    def _check_snmp(output, acl="2333"):
        acl = str(acl or "2333").strip()
        result = {"status": "FAIL", "details": []}
        acl_found = community_found = community_with_acl = False
        weak = False
        v3_found = False
        for raw in (output or "").split("\n"):
            line = raw.strip()
            low = line.lower()
            if ("snmp-server access-list ipv4 %s" % acl) in line or \
                    ("snmp-server access-list %s" % acl) in line:
                acl_found = True
                result["details"].append("找到 ACL %s" % acl)
            if "snmp-server community" in low:
                community_found = True
                m = re.search(r"snmp-server\s+community\s+(\S+)", line,
                              re.IGNORECASE)
                if m and m.group(1).strip("\"'").lower() in _WEAK_COMMUNITIES:
                    weak = True
                if acl in line:
                    community_with_acl = True
                    result["details"].append("团体字已调用 ACL %s" % acl)
                else:
                    result["details"].append("团体字未调用 ACL %s" % acl)
            if "snmp-server user" in low or "snmp-server group" in low \
                    or "snmp-server host" in low and "v3" in low:
                v3_found = True
        if weak:
            result["details"].append("团体字为弱口令（public/private），须更换")
        if community_found and acl_found and community_with_acl and not weak:
            result["status"] = "PASS"
        elif not community_found and v3_found:
            # 仅 v3、无团体字：通用合规形态，不因缺团体字判失败
            result["status"] = "PASS"
            result["details"].append("未配置团体字，已配置 SNMPv3")
        elif community_found and (weak or not community_with_acl):
            result["status"] = "WARNING"
            if not community_with_acl:
                result["details"].append("团体字未正确调用 ACL %s" % acl)
        elif community_found and community_with_acl and not acl_found:
            result["status"] = "WARNING"
            result["details"].append("团体字引用了 ACL %s 但未找到该 ACL 定义" % acl)
        else:
            result["details"].append("SNMP 配置不完整")
        return result
