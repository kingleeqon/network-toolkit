# -*- coding: utf-8 -*-
"""S8 任务引擎竞态 + F8 参数归一化回归。"""
import tempfile
import threading
import time
import unittest

from core.message import MsgType
from core.params import normalize_params
from core.task_engine import CANCELLING, FAILED, SUCCEEDED, TaskEngine
from core.tool_base import BaseTool, ParamSpec


def _drain(engine, timeout=5.0):
    msgs = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        engine.poll(msgs.append)
        if engine.state not in ("RUNNING", "CANCELLING"):
            engine.poll(msgs.append)
            break
        time.sleep(0.01)
    return msgs


class _DoneThenCrash(BaseTool):
    id = "fake_done_crash"
    name = "假工具"
    result_columns = ["IP", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        emit("result", {"row": ["10.0.0.1", "成功", ""], "status": "OK"})
        emit("done", {"summary": {"total": 1}})
        raise RuntimeError("done 之后崩了")


class _SlowTool(BaseTool):
    id = "fake_slow"
    name = "慢工具"
    result_columns = ["状态"]

    def run(self, params, ctx, emit):
        ctx.cancel_event.wait(2.0)
        emit("done", {"summary": {}})


class TestEngineRace(unittest.TestCase):
    def test_done_then_exception_is_failed(self):
        with tempfile.TemporaryDirectory() as d:
            engine = TaskEngine(output_base=d)
            engine.start(_DoneThenCrash(), {})
            msgs = _drain(engine)
            self.assertEqual(engine.state, FAILED)
            dones = [m for m in msgs if m["type"] == MsgType.DONE]
            self.assertEqual(len(dones), 1)  # 终态 done 只发一次

    def test_start_rejected_while_cancelling(self):
        with tempfile.TemporaryDirectory() as d:
            engine = TaskEngine(output_base=d)
            engine.start(_SlowTool(), {})
            engine.cancel()
            self.assertEqual(engine.state, CANCELLING)
            with self.assertRaises(RuntimeError):
                engine.start(_SlowTool(), {})
            _drain(engine)

    def test_summary_result_file_truthful(self):
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            engine = TaskEngine(output_base=d)
            engine.start(_DoneThenCrash(), {})
            _drain(engine)
            summary = json.loads(
                (Path(engine.output_dir) / "summary.json").read_text(
                    encoding="utf-8"))
            self.assertEqual(summary["result_file"], "result.json")
            self.assertTrue((Path(engine.output_dir) / "result.json").exists())


class _ParamTool(BaseTool):
    id = "fake_params"
    name = "参数工具"
    params = [
        ParamSpec(key="name", label="名称", type="text", required=True),
        ParamSpec(key="path", label="路径", type="dir"),
        ParamSpec(key="count", label="数量", type="int", default=5, min=1, max=10),
        ParamSpec(key="flag", label="开关", type="bool", default=False),
        ParamSpec(key="mode", label="模式", type="choice", default="a",
                  options=[{"label": "甲", "value": "a"},
                           {"label": "乙", "value": "b"}]),
    ]

    def run(self, params, ctx, emit):
        emit("done", {"summary": {}})


class TestNormalizeParams(unittest.TestCase):
    def test_text_not_type_guessed(self):
        params, errors = normalize_params(
            _ParamTool(), {"name": "123", "path": "true"})
        self.assertEqual(errors, [])
        self.assertEqual(params["name"], "123")   # 文本 "123" 不变 int
        self.assertEqual(params["path"], "true")  # 路径 "true" 不变 bool

    def test_defaults_filled_and_converted(self):
        params, errors = normalize_params(_ParamTool(), {"name": "x"})
        self.assertEqual(errors, [])
        self.assertEqual(params["count"], 5)
        self.assertIs(params["flag"], False)
        self.assertEqual(params["mode"], "a")

    def test_int_string_negative_and_range(self):
        params, errors = normalize_params(
            _ParamTool(), {"name": "x", "count": "8"})
        self.assertEqual((params["count"], errors), (8, []))
        _p, errors = normalize_params(_ParamTool(), {"name": "x", "count": "-3"})
        self.assertTrue(any("不能小于" in e for e in errors))
        _p, errors = normalize_params(_ParamTool(), {"name": "x", "count": "abc"})
        self.assertTrue(any("应为整数" in e for e in errors))

    def test_required_and_choice(self):
        _p, errors = normalize_params(_ParamTool(), {})
        self.assertTrue(any("必填" in e for e in errors))
        _p, errors = normalize_params(
            _ParamTool(), {"name": "x", "mode": "不存在的选项"})
        self.assertTrue(any("可选范围" in e for e in errors))

    def test_bool_variants_and_explicit_clear(self):
        params, errors = normalize_params(
            _ParamTool(), {"name": "x", "flag": "yes", "path": ""})
        self.assertEqual(errors, [])
        self.assertIs(params["flag"], True)
        self.assertEqual(params["path"], "")  # 显式清空保留


if __name__ == "__main__":
    unittest.main()
