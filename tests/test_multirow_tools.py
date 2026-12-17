# -*- coding: utf-8 -*-
"""多行结果回归（第一批 S5/S6）：iface_desc 不丢接口、zte_check 明细可见。

全部假数据：文档保留 IP、编造的回显文本，不连真实设备。
"""
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path

from core.message import ItemStatus
from core.task_context import TaskContext
from tests.fake_ctx import FakeCtx
from tools.iface_desc import IfaceDescTool
from tools.zte_check import ZteCheckTool

Device = namedtuple("Device", ["hostname", "ip", "vendor"])


class _Logger(object):
    def info(self, *a):
        pass


def make_ctx(td):
    messages = []
    ctx = TaskContext("test", Path(td), lambda t, p: messages.append((t, p)),
                      _Logger())
    return ctx, messages


class TestRunParallelMultiRow(unittest.TestCase):
    def test_worker_returning_many_rows_emits_all(self):
        with tempfile.TemporaryDirectory() as td:
            ctx, messages = make_ctx(td)
            cols = ["IP", "接口", "状态", "失败原因"]
            ctx.run_parallel(
                [Device("sw1", "192.0.2.1", "huawei")],
                lambda dev: [[dev.ip, "Eth-Trunk1", "", ""],
                             [dev.ip, "Eth-Trunk2", "", ""],
                             [dev.ip, "Eth-Trunk3", "", ""]],
                result_columns=cols, max_workers=1)
            rows = [p["row"] for t, p in messages if t == "result"]
            self.assertEqual(len(rows), 3)
            self.assertEqual([r[1] for r in rows],
                             ["Eth-Trunk1", "Eth-Trunk2", "Eth-Trunk3"])
            self.assertTrue(all(r[2] == "成功" for r in rows))

    def test_worker_returning_empty_list_is_failure_row(self):
        with tempfile.TemporaryDirectory() as td:
            ctx, messages = make_ctx(td)
            ctx.run_parallel([Device("sw1", "192.0.2.1", "huawei")],
                             lambda dev: [],
                             result_columns=["IP", "状态", "失败原因"],
                             max_workers=1)
            results = [p for t, p in messages if t == "result"]
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["status"], ItemStatus.FAIL_PARSE.value)
            ctx.close()  # Windows 上日志句柄不关，临时目录删不掉

    def test_column_mismatch_becomes_failure_row_not_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            ctx, messages = make_ctx(td)
            ctx.run_parallel([Device("sw1", "192.0.2.1", "huawei")],
                             lambda dev: ["only-one-cell"],
                             result_columns=["IP", "状态", "失败原因"],
                             max_workers=1)
            results = [p for t, p in messages if t == "result"]
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["status"], ItemStatus.FAIL_PARSE.value)
            self.assertEqual(len(results[0]["row"]), 3)
            ctx.close()


class TestIfaceDescParse(unittest.TestCase):
    def test_parse_keeps_all_aggregates_and_full_desc(self):
        output = (
            "Eth-Trunk1 up up dT:to core switch A\n"
            "Eth-Trunk2 up up uT:to agg switch B\n"
            "GigabitEthernet0/0/1 up up dT:not aggregate\n"
        )
        parsed = IfaceDescTool._parse(output, Device("sw1", "192.0.2.1", "huawei"))
        self.assertEqual(parsed, [("Eth-Trunk1", "dT:to core switch A"),
                                  ("Eth-Trunk2", "uT:to agg switch B")])


class _FakeSession(object):
    def __init__(self, brief, snmp):
        self._brief = brief
        self._snmp = snmp

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send(self, cmd, timeout=30):
        return self._brief if "brief" in cmd else self._snmp


class _ZteCtx(FakeCtx):
    def __init__(self, output_dir, brief, snmp):
        super(_ZteCtx, self).__init__(output_dir)
        self._brief = brief
        self._snmp = snmp

    def load_devices(self, _path):
        return [Device("zte-sw1", "192.0.2.5", "zte")]

    def open_session(self, dev, timeout=30, paging_cmd=None):
        return _FakeSession(self._brief, self._snmp)

    def run_parallel(self, items, worker, result_columns=None, max_workers=10):
        # 用真框架的多行消费逻辑验证明细不丢、状态列不覆盖检查结果
        real = TaskContext("t", self.output_dir, self.emit, _Logger(),
                           cancel_event=self.cancel_event)
        try:
            return real.run_parallel(items, worker,
                                     result_columns=result_columns,
                                     max_workers=1)
        finally:
            real.close()


class TestZteCheck(unittest.TestCase):
    def test_detail_rows_and_pass_fail_visible(self):
        brief = (
            "cgei-0/1/0/1 up up 100G dT:to-core\n"
            "cgei-0/1/0/2 up up 100G\n"
            "smartgroup1 down down - NO_USE\n"
        )
        snmp = ("snmp-server community fake-community ro 2333\n"
                "snmp-server access-list ipv4 2333\n")
        with tempfile.TemporaryDirectory() as td:
            ctx = _ZteCtx(Path(td) / "out", brief, snmp)
            ZteCheckTool().run({"devices": "x", "concurrency": 1, "timeout": 5},
                               ctx, ctx.emit)
            rows = ctx.result_rows()
            # 3 接口明细 + SNMP + 汇总 = 5 行，明细不再被丢弃
            self.assertEqual(len(rows), 5)
            by_item = {r[2]: r for r in rows}
            self.assertEqual(by_item["接口:cgei-0/1/0/1"][3], "PASS")
            self.assertEqual(by_item["接口:cgei-0/1/0/2"][3], "FAIL")
            self.assertEqual(by_item["SNMP配置"][3], "PASS")
            self.assertEqual(by_item["汇总"][3], "FAIL")
            self.assertIn("cgei-0/1/0/2", by_item["汇总"][4])
            # 框架状态列是「成功」（检查执行成功），不再覆盖检查结果列
            self.assertTrue(all(r[5] == "成功" for r in rows))

    def test_no_interfaces_parsed_is_fail_not_pass(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = _ZteCtx(Path(td) / "out", "garbage output\n",
                          "snmp-server community fake ro 2333\n"
                          "snmp-server access-list ipv4 2333\n")
            ZteCheckTool().run({"devices": "x", "concurrency": 1, "timeout": 5},
                               ctx, ctx.emit)
            rows = ctx.result_rows()
            summary = [r for r in rows if r[2] == "汇总"][0]
            self.assertEqual(summary[3], "FAIL")


if __name__ == "__main__":
    unittest.main()
