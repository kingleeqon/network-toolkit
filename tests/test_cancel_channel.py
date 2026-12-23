# -*- coding: utf-8 -*-
"""取消通道回归：取消文件受理+确认、优雅收尾 CANCELLED 终态落盘、
宽限到期强行落盘、工具检查点。假工具/假数据，不连设备。"""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.bridge import BridgeRunner
from core.exit_codes import CLI_CANCELLED, describe
from core.task_engine import CANCELLED, TaskEngine
from core.tool_base import BaseTool


class _ResponsiveTool(BaseTool):
    """在检查点响应取消的工具：逐项产出，取消后立即返回。"""
    id = "responsive_tool"
    name = "假响应取消工具"
    result_columns = ["序号", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        i = 0
        while not ctx.cancelled():
            emit("result", {"row": [i, "成功", ""], "status": "OK"})
            i += 1
            time.sleep(0.02)
        ctx.log("工具已在检查点收尾", level="WARN")


class _UnresponsiveTool(BaseTool):
    """死活不看取消信号的工具（模拟卡在长超时连接里）。"""
    id = "unresponsive_tool"
    name = "假不响应工具"
    result_columns = ["序号", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        emit("result", {"row": [0, "成功", ""], "status": "OK"})
        time.sleep(params.get("sleep", 3.0))
        # 强行收尾后迟到的产出必须被引擎丢弃，统计与 summary 一致
        emit("result", {"row": [1, "成功", ""], "status": "OK"})


def make_engine(td, tool, params):
    os.environ["NETWORK_TOOLKIT_DATA"] = str(Path(td) / "appdata")
    engine = TaskEngine(output_base=str(Path(td) / "output"))
    engine.start(tool, params)
    return engine


def parse_lines(out):
    return [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]


class TestCancelFileChannel(unittest.TestCase):
    def test_cancel_file_graceful_cancelled_terminal(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _ResponsiveTool(), {})
            cancel_file = str(Path(td) / "cancel.flag")
            threading.Timer(0.3, lambda: Path(cancel_file).write_text(
                "cancel\n", encoding="utf-8")).start()
            out = io.StringIO()
            started = time.time()
            code = BridgeRunner(engine, out=out,
                                cancel_file=cancel_file).run(cancel_grace=5)
            elapsed = time.time() - started
            self.assertLess(elapsed, 3, "优雅收尾不该等满宽限")
            self.assertEqual(code, CLI_CANCELLED)
            self.assertEqual(engine.state, CANCELLED)
            self.assertFalse(engine.forced_cancel)

            lines = parse_lines(out)
            controls = [m["payload"] for m in lines if m["type"] == "__control__"]
            events = [c["event"] for c in controls]
            self.assertEqual(events, ["cancelling", "finished"],
                             "先回 cancelling 确认，再发 finished 终态")
            self.assertEqual(controls[0]["source"], "cancel_file")
            self.assertEqual(controls[1]["state"], CANCELLED)
            self.assertEqual(controls[1]["exit_code"], CLI_CANCELLED)
            self.assertTrue(controls[1]["cancelled"])
            self.assertFalse(controls[1]["forced_cancel"])

            summary = json.loads((Path(engine.output_dir) / "summary.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], CANCELLED)
            self.assertTrue(summary["cancelled"])
            self.assertFalse(summary["forced_cancel"])
            self.assertEqual(summary["stats"]["total"],
                             controls[1]["stats"]["total"])
            self.assertTrue((Path(engine.output_dir) / "result.json").exists())
            run_log = (Path(engine.output_dir) / "run.log").read_text(
                encoding="utf-8")
            self.assertIn("已下发取消指令", run_log)
            self.assertIn("任务结束：CANCELLED", run_log)
            self.assertFalse(os.path.exists(cancel_file),
                             "终态后取消文件应被清理")

    def test_unresponsive_tool_forced_cancelled_after_grace(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _UnresponsiveTool(), {"sleep": 2.0})
            cancel_file = str(Path(td) / "cancel.flag")
            threading.Timer(0.2, lambda: Path(cancel_file).write_text(
                "cancel\n", encoding="utf-8")).start()
            out = io.StringIO()
            started = time.time()
            code = BridgeRunner(engine, out=out,
                                cancel_file=cancel_file).run(cancel_grace=0.5)
            elapsed = time.time() - started
            self.assertLess(elapsed, 1.8, "宽限到期应强行落盘，不等工具睡完")
            self.assertEqual(code, CLI_CANCELLED)
            self.assertEqual(engine.state, CANCELLED)
            self.assertTrue(engine.forced_cancel)

            controls = [m["payload"] for m in parse_lines(out)
                        if m["type"] == "__control__"]
            self.assertEqual([c["event"] for c in controls],
                             ["cancelling", "finished"])
            self.assertTrue(controls[1]["forced_cancel"])
            summary = json.loads((Path(engine.output_dir) / "summary.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], CANCELLED)
            self.assertTrue(summary["forced_cancel"])
            self.assertEqual(summary["stats"]["total"], 1)
            self.assertTrue(any("未收尾" in w for w in summary["warnings"]))

            # 工具睡醒后迟到的 result 被丢弃，统计不漂移
            engine.thread.join(timeout=5)
            self.assertEqual(engine.stats["total"], 1)

    def test_stdin_cancel_still_acked(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _ResponsiveTool(), {})
            out = io.StringIO()
            stdin = io.StringIO('{"cmd":"cancel"}\n')
            code = BridgeRunner(engine, out=out,
                                cancel_fd=stdin).run(cancel_grace=5)
            self.assertEqual(code, CLI_CANCELLED)
            self.assertEqual(engine.state, CANCELLED)
            controls = [m["payload"] for m in parse_lines(out)
                        if m["type"] == "__control__"]
            self.assertEqual(controls[0]["event"], "cancelling")
            self.assertEqual(controls[0]["source"], "stdin")

    def test_engine_cancel_idempotent_log(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _ResponsiveTool(), {})
            self.assertTrue(engine.cancel())
            self.assertTrue(engine.cancel())
            self.assertTrue(engine.cancel())
            time.sleep(0.2)
            msgs = []
            for _ in range(100):
                if engine.poll(lambda m: msgs.append(m)) == 0:
                    break
            logs = [m["payload"]["msg"] for m in msgs
                    if str(getattr(m.get("type"), "value", m.get("type"))) == "log"]
            self.assertEqual(
                sum(1 for x in logs if "已下发取消指令" in x), 1,
                "重复取消只刷一条日志")
            self.assertEqual(engine.state, CANCELLED)


class _QuickTool(BaseTool):
    id = "quick_tool"
    name = "假快工具"
    result_columns = ["序号", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        emit("result", {"row": [99, "成功", ""], "status": "OK"})
        emit("done", {"summary": {"total": 1}})


class TestForcedThenRestart(unittest.TestCase):
    def test_zombie_worker_does_not_pollute_next_task(self):
        with tempfile.TemporaryDirectory() as td:
            engine = make_engine(td, _UnresponsiveTool(), {"sleep": 1.0})
            time.sleep(0.2)
            self.assertTrue(engine.force_cancelled())
            self.assertEqual(engine.state, CANCELLED)
            # 同一引擎立刻跑新任务：僵尸 worker 迟到的 result/done
            # 不能串进新任务的统计与终态
            engine.start(_QuickTool(), {})
            deadline = time.time() + 5
            while engine.state in ("RUNNING", "CANCELLING") and time.time() < deadline:
                engine.poll(lambda m: None)
                time.sleep(0.02)
            for _ in range(100):
                if engine.poll(lambda m: None) == 0:
                    break
            self.assertEqual(engine.state, "SUCCEEDED")
            self.assertEqual(engine.stats["total"], 1)
            self.assertEqual(engine.rows[0][0], 99)
            time.sleep(1.2)  # 等僵尸 worker 睡醒迟到 emit
            self.assertEqual(engine.stats["total"], 1)


class TestToolCheckpoints(unittest.TestCase):
    def test_crc_compare_cancelled_skips_excel(self):
        from tests.fake_ctx import FakeCtx
        from tools.crc_compare import CrcCompareTool
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for day in ("2026-01-01", "2026-01-02"):
                d = base / day
                d.mkdir()
                (d / "dev1.log").write_text("GigabitEthernet0/1 CRC 10\n",
                                            encoding="utf-8")
            ctx = FakeCtx(base / "out")
            ctx.cancel_event.set()
            CrcCompareTool().run(
                {"yesterday_dir": str(base / "2026-01-01"),
                 "today_dir": str(base / "2026-01-02")},
                ctx, ctx.emit)
            self.assertFalse((base / "out" / "result.xlsx").exists(),
                             "取消后不该再写 Excel")
            dones = [p for t, p in ctx.messages if t == "done"]
            self.assertEqual(len(dones), 1)
            self.assertTrue(dones[0]["summary"]["cancelled"])

    def test_alive_scan_cancel_returns_promptly(self):
        import infra.host_scan as hs
        orig = hs.ping_once
        hs.ping_once = lambda ip, timeout_ms, ttl: (
            time.sleep(0.5), (True, 1.0, 64, ""))[1]
        try:
            cancel = threading.Event()
            threading.Timer(0.15, cancel.set).start()
            started = time.time()
            out = hs.alive_scan(["10.0.0.%d" % i for i in range(1, 21)],
                                concurrency=2, cancel_event=cancel)
            elapsed = time.time() - started
        finally:
            hs.ping_once = orig
        self.assertLess(elapsed, 1.5, "取消后不该把剩余 IP 逐个排空")
        self.assertLess(len(out), 20)


class TestExitCode(unittest.TestCase):
    def test_cancelled_exit_code(self):
        self.assertEqual(CLI_CANCELLED, 3)
        self.assertEqual(describe(CLI_CANCELLED), "已取消")
        # 流水线语义里 3 是采集失败，不能被取消文案串掉
        self.assertEqual(describe(3, is_pipeline=True), "采集未成功")


if __name__ == "__main__":
    unittest.main()
