# -*- coding: utf-8 -*-
"""第二批回归（完善 wip 工具）：F2/F3/F4/F5/F6/S16。

全部假数据：文档保留 IP 段（192.0.2.0/24、198.51.100.0/24）、
编造回显/配置文本，不连真实设备，无真实凭证。
"""
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path

from infra.ini_utils import extract_port
from infra.vendor_parser import (
    detect_vendor, extract_interface_ips, extract_mgmt_loopback,
)
from tests.fake_ctx import FakeCtx
from tools.iface_desc import IfaceDescTool, _DESC_CMDS
from tools.ip_calc import IpCalcTool
from tools.ip_extract import IpExtractTool
from tools.session_extract import SessionExtractTool
from tools.zte_check import ZteCheckTool

Device = namedtuple("Device", ["hostname", "ip", "vendor"])


class TestIfaceDescBatch2(unittest.TestCase):
    def test_commands_cover_all_seven_vendors(self):
        self.assertEqual(set(_DESC_CMDS), {
            "huawei", "h3c", "ruijie", "zte", "fiberhome", "cisco", "dipu"})

    def test_parse_free_text_desc_cisco_style(self):
        output = (
            "Interface                      Status         Protocol Description\n"
            "Port-channel1                  up             up       to core switch\n"
            "Port-channel2                  admin down     down     NO_USE\n"
            "GigabitEthernet0/1            up             up       not aggregate\n"
        )
        parsed = IfaceDescTool._parse(output, Device("sw1", "192.0.2.1", "cisco"))
        self.assertEqual(parsed, [("Port-channel1", "to core switch")])

    def test_parse_dedupes_and_keeps_prefix_desc(self):
        output = (
            "Eth-Trunk1 up up dT:to core A\n"
            "Eth-Trunk1 up up dT:duplicate line\n"
            "Bridge-Aggregation2 up up uT:to agg B\n"
        )
        parsed = IfaceDescTool._parse(output, Device("sw1", "192.0.2.1", "h3c"))
        self.assertEqual(parsed, [("Eth-Trunk1", "dT:to core A"),
                                  ("Bridge-Aggregation2", "uT:to agg B")])

    def test_unknown_vendor_fails_instead_of_fallback(self):
        # 未知厂商必须明确失败，不再回退华为命令硬发
        class Ctx(FakeCtx):
            def load_devices(self, _p):
                return [Device("sw1", "192.0.2.1", "unknown-vendor-xyz")]

            def open_session(self, dev, timeout=30, paging_cmd=None):
                raise AssertionError("未知厂商不应尝试连接")

            def run_parallel(self, items, worker, result_columns=None,
                             max_workers=10):
                for item in items:
                    try:
                        worker(item)
                    except ValueError as e:
                        self.errors.append(str(e))

        with tempfile.TemporaryDirectory() as td:
            ctx = Ctx(Path(td) / "out")
            ctx.errors = []
            IfaceDescTool().run({"devices": "x"}, ctx, ctx.emit)
            self.assertEqual(len(ctx.errors), 1)
            self.assertIn("未收录接口描述命令", ctx.errors[0])


class TestVendorParserBatch2(unittest.TestCase):
    def test_detect_vendor_uppercase_and_new_vendors(self):
        self.assertEqual(detect_vendor("HUAWEI VRP software"), "huawei")
        self.assertEqual(detect_vendor("COMWARE platform"), "h3c")
        self.assertEqual(detect_vendor("FiberHome switch"), "fiberhome")
        self.assertEqual(detect_vendor("DPtech firewall"), "dptech")

    def test_block_terminator_stops_swallow(self):
        content = (
            "interface GigabitEthernet0/0/1\n"
            " ip address 192.0.2.1 255.255.255.0\n"
            "#\n"
            "ip route-static 198.51.100.0 255.255.255.0 192.0.2.254\n"
            " ip address 198.51.100.1 255.255.255.0\n"
        )
        rows = extract_interface_ips(content, "huawei")
        self.assertEqual([r["cidr"] for r in rows], ["192.0.2.1/24"])

    def test_prefix_forms_and_validation(self):
        content = (
            "interface Vlanif10\n"
            " ip address 192.0.2.1/24\n"
            "#\n"
            "interface Vlanif20\n"
            " ip address 198.51.100.1 24\n"
            "#\n"
            "interface Vlanif30\n"
            " ip address 999.1.1.1 255.255.255.0\n"
            "#\n"
            "interface Vlanif40\n"
            " ipv6 address 2001:db8::1/999\n"
            " ipv6 address dhcp\n"
            " ipv6 address 2001:db8::2/64\n"
        )
        rows = extract_interface_ips(content, "huawei")
        cidrs = [r["cidr"] for r in rows]
        self.assertIn("192.0.2.1/24", cidrs)
        self.assertIn("198.51.100.1/24", cidrs)
        self.assertIn("2001:db8::2/64", cidrs)
        self.assertEqual(len(rows), 3)  # 非法 IPv4/IPv6 前缀/dhcp 均不收录

    def test_multi_vrrp_picks_same_subnet(self):
        content = (
            "interface Vlanif10\n"
            " ip address 192.0.2.2 255.255.255.0\n"
            " vrrp vrid 1 virtual-ip 198.51.100.254\n"
            " vrrp vrid 2 virtual-ip 192.0.2.254\n"
        )
        rows = extract_interface_ips(content, "huawei")
        self.assertEqual(rows[0]["gateway"], "192.0.2.254")

    def test_zte_gei_not_mgmt_and_unknown_vlan_not_mgmt(self):
        zte = ("interface mgmt_eth\n ip address 192.0.2.10 255.255.255.0\n"
               "#\ninterface GEI_1/1/1\n ip address 198.51.100.1 255.255.255.0\n")
        # detect_vendor 需能认出 zte：加标识行
        result = extract_mgmt_loopback("zte_zxros\n" + zte)
        self.assertEqual(result["管理地址"], ["192.0.2.10/255.255.255.0"])
        unknown = ("interface Vlan100\n ip address 192.0.2.20 255.255.255.0\n")
        result2 = extract_mgmt_loopback(unknown)
        self.assertEqual(result2["管理地址"], [])


class TestIpExtractBatch2(unittest.TestCase):
    def test_relative_path_and_excludes_backup(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "cfg"
            (folder / "a").mkdir(parents=True)
            (folder / "b").mkdir()
            (folder / "_backup").mkdir()
            body = ("interface GigabitEthernet0/0/1\n"
                    " ip address 192.0.2.1 255.255.255.0\n#\n")
            (folder / "a" / "sw.cfg").write_text(body, encoding="utf-8")
            (folder / "b" / "sw.cfg").write_text(body, encoding="utf-8")
            (folder / "_backup" / "sw.cfg").write_text(body, encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            IpExtractTool().run({"folder": str(folder), "mode": "接口地址"},
                                ctx, ctx.emit)
            rels = sorted(r[1] for r in ctx.result_rows())
            self.assertEqual(len(rels), 2)  # _backup 不解析
            self.assertNotEqual(rels[0], rels[1])  # 同名靠相对路径区分

    def test_mgmt_mode_split_rows(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "cfg"
            folder.mkdir()
            (folder / "sw1.cfg").write_text(
                "huawei\n"
                "interface MEth0/0/1\n ip address 192.0.2.10 255.255.255.0\n#\n"
                "interface LoopBack0\n ip address 198.51.100.1 255.255.255.255\n#\n",
                encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            IpExtractTool().run({"folder": str(folder), "mode": "管理/环回口"},
                                ctx, ctx.emit)
            rows = ctx.result_rows()
            self.assertEqual([r[3] for r in rows], ["管理口", "环回口"])
            self.assertEqual(rows[0][4], "192.0.2.10/255.255.255.0")
            self.assertEqual(rows[1][4], "198.51.100.1/255.255.255.255")

    def test_cancel_stops_offline_tool(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "cfg"
            folder.mkdir()
            for i in range(5):
                (folder / ("sw%d.cfg" % i)).write_text(
                    "interface GigabitEthernet0/0/1\n"
                    " ip address 192.0.2.1 255.255.255.0\n", encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            ctx.cancel_event.set()
            IpExtractTool().run({"folder": str(folder), "mode": "接口地址"},
                                ctx, ctx.emit)
            self.assertEqual(ctx.result_rows(), [])


class TestZteCheckBatch2(unittest.TestCase):
    def test_status_combinations(self):
        brief = (
            "cgei-0/1/0/1 up down 100G dT:to-core\n"
            "cgei-0/1/0/2 down up 100G NO_USE\n"
            "cgei-0/1/0/3 up up 100G xT:wrong-prefix\n"
        )
        rows = ZteCheckTool._check_interfaces(brief)
        self.assertEqual([r["status"] for r in rows],
                         ["WARNING", "WARNING", "FAIL"])

    def test_parameterized_prefix_and_acl(self):
        brief = "cgei-0/1/0/1 up up 100G LINK:to-core\n"
        rows = ZteCheckTool._check_interfaces(brief, prefixes=("LINK:",))
        self.assertEqual(rows[0]["status"], "PASS")
        snmp = ("snmp-server community fake-ro ro 2000\n"
                "snmp-server access-list ipv4 2000\n")
        self.assertEqual(ZteCheckTool._check_snmp(snmp, acl="2000")["status"],
                         "PASS")
        self.assertEqual(ZteCheckTool._check_snmp(snmp, acl="2333")["status"],
                         "WARNING")

    def test_snmp_weak_and_v3(self):
        weak = ("snmp-server community public ro 2333\n"
                "snmp-server access-list ipv4 2333\n")
        self.assertEqual(ZteCheckTool._check_snmp(weak)["status"], "WARNING")
        v3 = "snmp-server user fakeuser fakegroup v3\n"
        self.assertEqual(ZteCheckTool._check_snmp(v3)["status"], "PASS")


class TestIpCalcBatch2(unittest.TestCase):
    def _run_text(self, td, text):
        ctx = FakeCtx(Path(td) / "out")
        IpCalcTool().run({"input_text": text}, ctx, ctx.emit)
        return ctx.result_rows()

    def test_input_forms(self):
        with tempfile.TemporaryDirectory() as td:
            rows = self._run_text(td, (
                "# 注释行\n"
                "192.0.2.1\n"
                "192.0.2.1/255.255.255.0, 198.51.100.0/24; 2001:db8::1\n"
                "192.0.2.0 - 192.0.2.255  # 范围\n"
                "2001:db8::1 999\n"
                "999.1.1.1/24\n"
            ))
            ok = [r for r in rows if r[5] == "成功"]
            fail = [r for r in rows if r[5] == "失败"]
            self.assertEqual(len(ok), 5)
            self.assertEqual(len(fail), 2)
            self.assertEqual(ok[0][3], "192.0.2.1/32")
            self.assertIn("192.0.2.0/24", ok[4][4])

    def test_range_reverse_fails(self):
        with tempfile.TemporaryDirectory() as td:
            rows = self._run_text(td, "192.0.2.255 - 192.0.2.0\n")
            self.assertEqual(rows[0][5], "失败")

    def test_validate_params_requires_input(self):
        self.assertTrue(IpCalcTool().validate_params({}))


class TestSessionExtractBatch2(unittest.TestCase):
    def test_relative_path_protocol_port_and_same_name(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "sessions"
            (folder / "a").mkdir(parents=True)
            (folder / "b").mkdir()
            body = ('S:"Username"=fakeuser\n'
                    'S:"Hostname"=192.0.2.1\n'
                    'S:"Protocol Name"=SSH2\n'
                    'D:"[SSH2] Port"=00000016\n')
            (folder / "a" / "sw1.ini").write_text(body, encoding="utf-8")
            (folder / "b" / "sw1.Ini").write_text(body, encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionExtractTool().run({"folder": str(folder), "mode": "主机信息"},
                                     ctx, ctx.emit)
            rows = ctx.result_rows()
            self.assertEqual(len(rows), 2)
            self.assertNotEqual(rows[0][1], rows[1][1])  # 相对路径区分同名
            self.assertEqual(rows[0][4], "SSH2")
            self.assertEqual(rows[0][5], "22")  # 00000016 十六进制 = 22

    def test_extract_port_decimal(self):
        self.assertEqual(extract_port('D:"[Telnet] Port"=23\n'), "23")
        self.assertIsNone(extract_port('S:"Hostname"=192.0.2.1\n'))


class TestWipRemoval(unittest.TestCase):
    def test_batch2_tools_no_longer_wip(self):
        for tool in (IfaceDescTool, IpExtractTool, ZteCheckTool,
                     IpCalcTool, SessionExtractTool):
            self.assertFalse(getattr(tool, "wip", False), tool.id)


if __name__ == "__main__":
    unittest.main()
