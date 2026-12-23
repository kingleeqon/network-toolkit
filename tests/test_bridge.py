# -*- coding: utf-8 -*-
"""bridge 超时与消息排空回归（第一批 S9/S10）。假工具，不连设备。"""
import io
import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from core.bridge import BridgeRunner
from core.exit_codes import CLI_CANCELLED, CLI_FAILED, CLI_OK
from core.task_engine import CANCELLED, SUCCEEDED, TaskEngine
from core.tool_base import BaseTool


class _ManyRowsTool(BaseTool):
    id = "many_rows"
    name = "假多行工具"
    result_columns = ["序号", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        for i in range(params.get("count", 1200)):
            emit("result", {"row": [i, "成功", ""], "status": "OK"})
        emit("done", {"summary": {"total": params.get("count", 1200)}})


class _SlowTool(BaseTool):
    id = "slow_tool"
    name = "假慢工具"
    result_columns = ["状态", "失败原因"]

    def run(self, params, ctx, emit):
        while not ctx.cancel_event.is_set():
            time.sleep(0.02)
        emit("done", {"summary": {"total": 0}})


def make_engine(td, tool, params):
    os.environ["NETWORK_TOOLKIT_DATA"] = str(Path(td) / "appdata")
    engine = TaskEngine(output_base=str(Path(td) / "output"))
    engine.start(tool, params)
    return engine


class TestBridgeDrain(unittest.TestCase):
    def test_drain_more_than_500_messages(self):
        # S10：结束瞬间积压 >500 条时尾部不能丢
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _ManyRowsTool(), {"count": 1200})
            out = io.StringIO()
            code = BridgeRunner(engine, out=out).run()
            lines = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
            results = [m for m in lines if m["type"] == "result"]
            self.assertEqual(code, CLI_OK)
            self.assertEqual(engine.state, SUCCEEDED)
            self.assertEqual(len(results), 1200)
            self.assertEqual(results[-1]["payload"]["row"][0], 1199)
            control = [m for m in lines if m["type"] == "__control__"]
            self.assertEqual(len(control), 1)
            self.assertEqual(control[0]["payload"]["stats"]["total"], 1200)

    def test_no_timeout_by_default_signature(self):
        # S9：默认不限时，不再有 3600 秒硬超时
        import inspect
        sig = inspect.signature(BridgeRunner.run)
        self.assertIsNone(sig.parameters["timeout"].default)

    def test_explicit_timeout_cancels_and_waits(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _SlowTool(), {})
            out = io.StringIO()
            started = time.time()
            code = BridgeRunner(engine, out=out).run(timeout=0.3, cancel_grace=5)
            elapsed = time.time() - started
            # 超时走取消通道：终态 CANCELLED、退出码 3，不再冒充失败
            self.assertEqual(code, CLI_CANCELLED)
            self.assertEqual(engine.state, CANCELLED)
            self.assertLess(elapsed, 5)



class DeepScanBoolParamsTest(unittest.TestCase):
    def test_smb_false_string_stays_off(self):
        # Rust 参数全是字符串：smb="false" 以前 bool("false")=True，
        # 用户关了 SMB 探测还会去探 445。
        import infra.host_scan as hs
        import main as app_main
        captured = {}
        orig = hs.deep_scan
        hs.deep_scan = lambda ip, ttl=255, do_smb=False, do_ports=True: captured.update(
            ip=ip, do_smb=do_smb, do_ports=do_ports) or {"ip": ip}
        try:
            with unittest.mock.patch("sys.stdout", io.StringIO()):
                app_main.run_bridge_action("deep_scan", {"ip": "127.0.0.1", "smb": "false", "do_ports": "true"})
            self.assertFalse(captured["do_smb"])
            self.assertTrue(captured["do_ports"])
            with unittest.mock.patch("sys.stdout", io.StringIO()):
                app_main.run_bridge_action("deep_scan", {"ip": "127.0.0.1", "smb": "true", "do_ports": "false"})
            self.assertTrue(captured["do_smb"])
            self.assertFalse(captured["do_ports"])
        finally:
            hs.deep_scan = orig

if __name__ == "__main__":
    unittest.main()
