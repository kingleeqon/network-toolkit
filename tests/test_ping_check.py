# -*- coding: utf-8 -*-
"""批量 Ping：Windows 中英文输出解析、未解析目标出结果行、端到端返回。"""
import tempfile
import unittest
from pathlib import Path


# 脱敏的中文版 Windows ping 输出（GBK 字节，现场就是这个形态）
_WIN_CN_OK = (
    "\r\n正在 Ping 192.0.2.1 具有 64 字节的数据:\r\n"
    "来自 192.0.2.1 的回复: 字节=64 时间<1ms TTL=128\r\n"
    "\r\n192.0.2.1 的 Ping 统计信息:\r\n"
    "    数据包: 已发送 = 1，已接收 = 1，丢失 = 0 (0% 丢失)，\r\n"
    "往返行程的估计时间(以毫秒为单位):\r\n"
    "    最短 = 0ms，最长 = 0ms，平均 = 0ms\r\n")
_WIN_CN_TIMEOUT = (
    "\r\n正在 Ping 192.0.2.2 具有 64 字节的数据:\r\n"
    "请求超时。\r\n"
    "\r\n192.0.2.2 的 Ping 统计信息:\r\n"
    "    数据包: 已发送 = 1，已接收 = 0，丢失 = 1 (100% 丢失)，\r\n")
_WIN_CN_UNREACH = (
    "\r\n正在 Ping 192.0.2.3 具有 64 字节的数据:\r\n"
    "来自 192.0.2.254 的回复: 无法访问目标主机。\r\n")
_WIN_EN_OK = (
    "\r\nPinging 192.0.2.1 with 64 bytes of data:\r\n"
    "Reply from 192.0.2.1: bytes=64 time=12ms TTL=64\r\n"
    "\r\nPing statistics for 192.0.2.1:\r\n"
    "    Packets: Sent = 1, Received = 1, Lost = 0 (0% loss),\r\n"
    "Approximate round trip times in milli-seconds:\r\n"
    "    Minimum = 12ms, Maximum = 12ms, Average = 12ms\r\n")
_WIN_EN_UNREACH = (
    "Reply from 192.0.2.254: Destination host unreachable.\r\n")


class TestParsePingOutput(unittest.TestCase):
    def test_chinese_gbk_reply(self):
        from core.textio import decode_bytes
        from infra.ping_runner import parse_ping_rtts
        text = decode_bytes(_WIN_CN_OK.encode("gbk"))
        self.assertEqual(parse_ping_rtts(text), [0.5])   # <1ms 记 0.5

    def test_chinese_timeout_and_unreachable(self):
        from core.textio import decode_bytes
        from infra.ping_runner import parse_ping_rtts
        self.assertEqual(
            parse_ping_rtts(decode_bytes(_WIN_CN_TIMEOUT.encode("gbk"))), [])
        self.assertEqual(
            parse_ping_rtts(decode_bytes(_WIN_CN_UNREACH.encode("gbk"))), [])

    def test_english_reply(self):
        from infra.ping_runner import parse_ping_rtts
        self.assertEqual(parse_ping_rtts(_WIN_EN_OK), [12.0])
        self.assertEqual(parse_ping_rtts(_WIN_EN_UNREACH), [])


class _FakeEngine(object):
    """假引擎：192.0.2.1 可达，192.0.2.2 丢一半包。"""
    name = "系统ping"

    def check_available(self):
        return True

    def probe(self, target, params, cancel_event, on_packet=None):
        from infra.ping_runner import PingResult, summarize
        count = int(params.get("packet_count", 4))
        series = []
        for seq in range(1, count + 1):
            rtt = None
            if target.ip == "192.0.2.1":
                rtt = 1.0
            elif seq % 2 == 1:
                rtt = 20.0
            if rtt is not None:
                series.append((seq, rtt))
            if on_packet:
                on_packet(seq, rtt)
        res = PingResult(target=target, engine=self.name, sent=count,
                         elapsed_ms=10)
        summarize(res, series)
        return res


def _run_tool(params):
    from tools import ping_check
    orig = ping_check.build_engine
    ping_check.build_engine = lambda name: _FakeEngine()
    try:
        with tempfile.TemporaryDirectory() as d:
            # 用真 TaskContext：结果行 emit/状态回填/列数校验全链路都覆盖
            import logging
            import threading
            from core.task_context import TaskContext
            out = Path(d) / "output" / "ping_check" / "t1"
            out.mkdir(parents=True)
            messages = []
            ctx = TaskContext("t1", out,
                              lambda t, p: messages.append((t, p)),
                              logging.getLogger("test"),
                              threading.Event())
            ctx.messages = messages
            ctx.result_rows = lambda: [p["row"] for t, p in messages
                                       if str(t) in ("result", "MsgType.RESULT")
                                       or getattr(t, "value", t) == "result"]
            tool = ping_check.PingCheckTool()
            ctx._tool = tool
            tool.run(params, ctx, ctx.emit)
            ctx.close()
            return ctx
    finally:
        ping_check.build_engine = orig


_BASE = {"target_mode": "多主机", "engine": "系统ping",
         "run_mode": "指定包数", "packet_count": 4, "interval_ms": 100,
         "timeout_ms": 500, "chart_refresh_ms": 100, "concurrency": 4}


class TestPingEndToEnd(unittest.TestCase):
    def test_multi_targets_return_rows(self):
        ctx = _run_tool(dict(_BASE, multi_targets="192.0.2.1,192.0.2.2"))
        rows = {r[0]: r for r in ctx.result_rows()}
        self.assertEqual(set(rows), {"192.0.2.1", "192.0.2.2"})
        ok = rows["192.0.2.1"]
        self.assertEqual(ok[12], "可达")        # Ping判定
        self.assertEqual(ok[13], "成功")        # 状态（框架回填）
        self.assertEqual((ok[5], ok[6], ok[7]), (4, 4, 0.0))
        half = rows["192.0.2.2"]
        self.assertEqual(half[12], "部分丢包")
        self.assertEqual((half[5], half[6], half[7]), (4, 2, 50.0))
        # 列数与 result_columns 对齐
        from tools.ping_check import PingCheckTool
        for row in rows.values():
            self.assertEqual(len(row), len(PingCheckTool.result_columns))

    def test_unresolved_host_still_returns_row(self):
        # 以前解析失败目标被丢掉，结果表一行都没有
        from infra import ping_runner
        orig = ping_runner._resolve_host
        ping_runner._resolve_host = lambda host, attempts=3: (None, 0)
        try:
            ctx = _run_tool(dict(_BASE, target_mode="单主机",
                                 single_target="no-such-host.example"))
        finally:
            ping_runner._resolve_host = orig
        rows = ctx.result_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][12], "解析失败")
        self.assertIn("DNS 解析失败", rows[0][15])   # 具体原因不被覆盖

    def test_default_run_mode_is_packet_count(self):
        from tools.ping_check import PingCheckTool
        spec = [p for p in PingCheckTool.params if p.key == "run_mode"][0]
        self.assertEqual(spec.default, "指定包数")

    def test_system_engine_command_platform(self):
        import sys
        from infra.ping_runner import PingTarget, SystemPingEngine
        eng = SystemPingEngine()
        cmd = eng._command(PingTarget(ip="192.0.2.1", version=4),
                           {"packet_size": 64, "ttl": 255,
                            "timeout_ms": 500}, 1)
        if sys.platform.startswith("win"):
            self.assertEqual(cmd[1:3], ["-n", "1"])
        else:
            self.assertEqual(cmd[1:3], ["-c", "1"])


if __name__ == "__main__":
    unittest.main()
