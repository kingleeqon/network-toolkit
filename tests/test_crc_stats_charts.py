# -*- coding: utf-8 -*-
"""Sai 真 Windows + 真实数据测试发现的 3 个问题回归：

1. 统计口径：summary/控制台 total 是结果行数（661 台设备只展示 175 行），
   真实工作量必须进 tool_summary 并写清口径。
2. CLI 模式图表不落盘：无界面生成 8 张图却拿不到 PNG。
3. 历史不足持续恶化静默降级：只出 1 张图却报 SUCCEEDED，应为 PARTIAL。
"""
import json
import tempfile
import time
import unittest
from pathlib import Path

from core.task_engine import PARTIAL, SUCCEEDED, TaskEngine
from core.tool_base import BaseTool

try:
    import pandas  # noqa: F401
    import matplotlib  # noqa: F401
    HAS_DEPS = True
except ImportError:
    HAS_DEPS = False


def _drain(engine, timeout=30.0):
    msgs = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        engine.poll(msgs.append)
        if engine.state not in ("RUNNING", "CANCELLING"):
            engine.poll(msgs.append)
            break
        time.sleep(0.01)
    return msgs


def _summary(engine):
    return json.loads((Path(engine.output_dir) / "summary.json")
                      .read_text(encoding="utf-8"))


class _ChartTool(BaseTool):
    id = "fake_chart"
    name = "假图表工具"
    result_columns = ["说明", "状态", "失败原因"]
    empty_result_ok = True

    def run(self, params, ctx, emit):
        from matplotlib.figure import Figure
        fig = Figure(figsize=(4.2, 2.85), layout="constrained")
        ax = fig.add_subplot(111)
        ax.barh([0, 1], [10, 20])
        ax.set_title("中文标题/含:非法*字符?")
        emit("chart", {"figure": fig, "title": "2026-12-14 全局排行/Top:2"})
        emit("done", {"summary": {"charts": 1, "records": 999},
                      "warnings": ["历史不足，持续恶化图未生成"]})


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestEngineStatsChartsWarnings(unittest.TestCase):
    def test_cli_save_charts_png_and_partial(self):
        with tempfile.TemporaryDirectory() as d:
            engine = TaskEngine(output_base=d, save_charts=True)
            engine.start(_ChartTool(), {})
            _drain(engine)
            # 部分完成 -> PARTIAL，不报全成功也不判失败
            self.assertEqual(engine.state, PARTIAL)
            self.assertEqual(engine.warnings, ["历史不足，持续恶化图未生成"])
            # 图表落盘：序号_清洗后中文标题.png，非法字符被替换
            self.assertEqual(len(engine.chart_files), 1)
            rel = engine.chart_files[0]
            self.assertTrue(rel.startswith("charts/01_"), rel)
            self.assertTrue(rel.endswith(".png"), rel)
            for bad in '/:*?"<>|':
                self.assertNotIn(bad, Path(rel).name)
            png = Path(engine.output_dir) / rel
            self.assertTrue(png.is_file() and png.stat().st_size > 1000)
            # summary 口径：stats 是结果行（0），真实工作量在 tool_summary
            data = _summary(engine)
            self.assertEqual(data["stats"]["total"], 0)
            self.assertIn("结果行", data["stats_scope"])
            self.assertEqual(data["tool_summary"]["records"], 999)
            self.assertEqual(data["warnings"], engine.warnings)
            self.assertEqual(data["chart_files"], engine.chart_files)
            self.assertEqual(data["status"], PARTIAL)

    def test_gui_mode_no_chart_files(self):
        with tempfile.TemporaryDirectory() as d:
            engine = TaskEngine(output_base=d)  # GUI/bridge 默认不落盘
            engine.start(_ChartTool(), {})
            _drain(engine)
            self.assertEqual(engine.chart_files, [])
            self.assertFalse((Path(engine.output_dir) / "charts").exists())


def _huawei_log(crc1, crc2):
    return ("Huawei VRP Software\n"
            "GigabitEthernet0/0/1 current state : UP\n"
            "  CRC: %d\n"
            "GigabitEthernet0/0/2 current state : UP\n"
            "  CRC: %d\n" % (crc1, crc2))


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestCrcCompareStats(unittest.TestCase):
    def test_summary_counts_devices_not_shown_rows(self):
        from tools.crc_compare import CrcCompareTool
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            y, t = root / "2026-12-13", root / "2026-12-14"
            y.mkdir(); t.mkdir()
            # 2 台两天都有（1 台有变化），1 台只有今日 -> 跳过
            (y / "sw1.log").write_text(_huawei_log(100, 50), encoding="utf-8")
            (t / "sw1.log").write_text(_huawei_log(160, 50), encoding="utf-8")
            (y / "sw2.log").write_text(_huawei_log(10, 20), encoding="utf-8")
            (t / "sw2.log").write_text(_huawei_log(10, 20), encoding="utf-8")
            (t / "sw3.log").write_text(_huawei_log(1, 2), encoding="utf-8")
            engine = TaskEngine(output_base=str(root / "output"))
            engine.start(CrcCompareTool(),
                         {"yesterday_dir": str(y), "today_dir": str(t)})
            _drain(engine)
            data = _summary(engine)
            ts = data["tool_summary"]
            self.assertEqual(ts["devices_total"], 3)
            self.assertEqual(ts["devices_processed"], 2)
            self.assertEqual(ts["devices_skipped"], 1)
            self.assertEqual(ts["records"], 4)
            self.assertEqual(ts["changed_interfaces"], 1)
            self.assertEqual(ts["shown_rows"], 1)
            # 结果行口径与工作量口径分开：stats.total 只是展示行数
            self.assertEqual(data["stats"]["total"], 1)
            # 有设备跳过 -> PARTIAL + 摘要警告可见
            self.assertEqual(engine.state, PARTIAL)
            self.assertTrue(any("跳过" in w for w in data["warnings"]))


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestCrcTrendPartialAndCharts(unittest.TestCase):
    def _history(self, root):
        import pandas as pd
        hist = root / "hist"
        for i, (day, diff) in enumerate([("2026-12-13", 10),
                                         ("2026-12-14", 60)]):
            day_dir = hist / ("2026121%d-083000_x" % (3 + i))
            day_dir.mkdir(parents=True)
            pd.DataFrame([{
                "日期": day, "设备名称": "核心-01",
                "接口名称": "GigabitEthernet0/0/1",
                "今日CRC值": 100 + diff, "昨日CRC值": 100,
                "CRC差值": diff, "厂商": "华为",
            }]).to_excel(str(day_dir / "result.xlsx"), index=False)
        return hist

    def test_two_days_worsening_partial_and_png_saved(self):
        from tools.crc_trend import CrcTrendTool
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            hist = self._history(root)
            engine = TaskEngine(output_base=str(root / "output"),
                                save_charts=True)
            engine.start(CrcTrendTool(), {
                "history_dir": str(hist), "show_global": True,
                "show_worsening": True, "worsen_days": 3,
                "show_vendor": False, "show_device": False,
                "show_trend": False, "top_n": 20, "log_axis": True})
            _drain(engine)
            # 2 天历史判断不了持续恶化：出图了但状态 PARTIAL，原因进摘要
            self.assertEqual(engine.state, PARTIAL)
            data = _summary(engine)
            self.assertTrue(any("持续恶化" in w for w in data["warnings"]),
                            data["warnings"])
            ts = data["tool_summary"]
            self.assertEqual(ts["history_rows"], 2)
            self.assertEqual(ts["history_days"], 2)
            self.assertEqual(ts["charts"], 1)
            self.assertEqual(data["stats"]["total"], 0)  # 不 emit 结果行
            # CLI 图表落盘
            self.assertEqual(len(engine.chart_files), 1)
            png = Path(engine.output_dir) / engine.chart_files[0]
            self.assertTrue(png.is_file() and png.stat().st_size > 1000)

    def test_enough_history_succeeded(self):
        # 历史够、图都出齐时仍是 SUCCEEDED，不被警告误伤
        import pandas as pd
        from tools.crc_trend import CrcTrendTool
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            hist = root / "hist"
            for i, diff in enumerate([10, 20, 30]):
                day = "2026-12-%02d" % (12 + i)
                day_dir = hist / ("2026121%d-083000_x" % (2 + i))
                day_dir.mkdir(parents=True)
                pd.DataFrame([{
                    "日期": day, "设备名称": "核心-01",
                    "接口名称": "GigabitEthernet0/0/1",
                    "今日CRC值": 100 + diff, "昨日CRC值": 100,
                    "CRC差值": diff, "厂商": "华为",
                }]).to_excel(str(day_dir / "result.xlsx"), index=False)
            engine = TaskEngine(output_base=str(root / "output"),
                                save_charts=True)
            engine.start(CrcTrendTool(), {
                "history_dir": str(hist), "show_global": True,
                "show_worsening": True, "worsen_days": 3,
                "show_vendor": False, "show_device": False,
                "show_trend": False, "top_n": 20, "log_axis": True})
            _drain(engine)
            self.assertEqual(engine.state, SUCCEEDED, engine.warnings)
            self.assertEqual(engine.tool_summary["charts"], 2)
            self.assertEqual(len(engine.chart_files), 2)


if __name__ == "__main__":
    unittest.main()
