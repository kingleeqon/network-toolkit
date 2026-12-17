# -*- coding: utf-8 -*-
"""状态判定与离线工具回归（第一批 S7/S15）。

出错/空结果不再判成功；ip_extract 不依赖 pandas、无 openpyxl 降级 CSV。
样本全部脱敏（文档保留 IP 段）。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.errors import ConfigError
from core.result_writer import export_rows
from core.task_engine import FAILED, SUCCEEDED, TaskEngine
from core.tool_base import BaseTool
from tests.fake_ctx import FakeCtx
from tools.host_scan import HostScanTool
from tools.ip_calc import IpCalcTool
from tools.ip_extract import IpExtractTool
from tools.session_extract import SessionExtractTool


def run_engine(tool, params, td):
    os.environ["NETWORK_TOOLKIT_DATA"] = str(Path(td) / "appdata")
    engine = TaskEngine(output_base=str(Path(td) / "output"))
    engine.start(tool, params)
    deadline = time.time() + 10
    while engine.state in ("RUNNING", "CANCELLING") and time.time() < deadline:
        engine.poll(lambda msg: None)
        time.sleep(0.01)
    # 收尾排空
    for _ in range(20):
        if engine.poll(lambda msg: None) == 0:
            break
    return engine


class _ErrorTool(BaseTool):
    id = "error_tool"
    name = "假错误工具"
    result_columns = ["状态", "失败原因"]

    def run(self, params, ctx, emit):
        emit("error", {"msg": "参数非法（假）"})
        emit("done", {"summary": {"total": 0}})


class _EmptyTool(BaseTool):
    id = "empty_tool"
    name = "假空结果工具"
    result_columns = ["状态", "失败原因"]
    empty_result_ok = False

    def run(self, params, ctx, emit):
        emit("done", {"summary": {"total": 0}})


class TestEngineStatus(unittest.TestCase):
    def test_emit_error_fails_task(self):
        with tempfile.TemporaryDirectory() as td:
            engine = run_engine(_ErrorTool(), {}, td)
            self.assertEqual(engine.state, FAILED)

    def test_empty_result_not_ok_fails(self):
        with tempfile.TemporaryDirectory() as td:
            engine = run_engine(_EmptyTool(), {}, td)
            self.assertEqual(engine.state, FAILED)

    def test_host_scan_bad_param_fails(self):
        with tempfile.TemporaryDirectory() as td:
            engine = run_engine(HostScanTool(), {"network": "not-a-network"}, td)
            self.assertEqual(engine.state, FAILED)

    def test_ip_extract_no_files_fails_via_engine(self):
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty"
            empty.mkdir()
            engine = run_engine(IpExtractTool(),
                                {"folder": str(empty), "mode": "接口地址"}, td)
            self.assertEqual(engine.state, FAILED)


class TestOfflineTools(unittest.TestCase):
    def test_ip_extract_without_pandas_and_csv_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "cfg"
            folder.mkdir()
            (folder / "sw1.cfg").write_text(
                "sysname SW1\n"
                "interface GigabitEthernet0/0/1\n"
                " ip address 192.0.2.1 255.255.255.0\n#\n",
                encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            # pandas 不可用也不影响；openpyxl 不可用时导出降级 CSV
            with mock.patch.dict(sys.modules, {"pandas": None, "openpyxl": None}):
                IpExtractTool().run({"folder": str(folder), "mode": "接口地址"},
                                    ctx, ctx.emit)
            rows = ctx.result_rows()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][4], "192.0.2.1/24")  # 地址段列（第二批加了相对路径列）
            self.assertTrue((ctx.output_dir / "result.csv").is_file())

    def test_ip_extract_bad_mode_raises(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = FakeCtx(Path(td) / "out")
            with self.assertRaises(ConfigError):
                IpExtractTool().run({"folder": td, "mode": "乱填"}, ctx, ctx.emit)

    def test_ip_extract_gbk_config(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "cfg"
            folder.mkdir()
            text = ("interface GigabitEthernet0/0/1\n"
                    " description 中文描述\n"
                    " ip address 192.0.2.1 255.255.255.0\n")
            (folder / "sw1.cfg").write_bytes(text.encode("gbk"))
            ctx = FakeCtx(Path(td) / "out")
            IpExtractTool().run({"folder": str(folder), "mode": "接口地址"},
                                ctx, ctx.emit)
            self.assertEqual(ctx.result_rows()[0][4], "192.0.2.1/24")

    def test_session_extract_no_files_raises(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = FakeCtx(Path(td) / "out")
            with self.assertRaises(ConfigError):
                SessionExtractTool().run({"folder": td, "mode": "主机信息"},
                                         ctx, ctx.emit)

    def test_session_extract_missing_field_partial(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "sessions"
            folder.mkdir()
            (folder / "sw1.ini").write_text('S:"Hostname"=192.0.2.1\n',
                                            encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionExtractTool().run({"folder": str(folder), "mode": "主机信息"},
                                     ctx, ctx.emit)
            self.assertEqual(ctx.result_statuses(), ["PARTIAL_OK"])
            self.assertEqual(ctx.result_rows()[0][2], "未找到")  # Username 列（加了相对路径列）

    def test_ip_calc_empty_file_raises(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.txt"
            src.write_text("\n\n", encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            with self.assertRaises(ConfigError):
                IpCalcTool().run({"input_file": str(src)}, ctx, ctx.emit)

    def test_ip_calc_rows_and_line_numbers(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.txt"
            src.write_text("192.0.2.1 255.255.255.0\n\nbad-line\n198.51.100.0/24\n",
                           encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            IpCalcTool().run({"input_file": str(src)}, ctx, ctx.emit)
            rows = ctx.result_rows()
            self.assertEqual([r[0] for r in rows], [1, 3, 4])  # 原始行号
            self.assertEqual(rows[0][3], "192.0.2.1/24")
            self.assertEqual(rows[1][5], "失败")
            self.assertTrue(rows[1][6])  # 失败原因落盘/上表

    def test_export_rows_csv_fallback_without_openpyxl(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(sys.modules, {"openpyxl": None}):
                saved = export_rows([["a", "b"]], ["列1", "列2"],
                                    str(Path(td) / "result.xlsx"))
            self.assertTrue(saved.endswith(".csv"))
            self.assertTrue(Path(saved).is_file())


if __name__ == "__main__":
    unittest.main()
