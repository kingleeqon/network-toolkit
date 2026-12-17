# -*- coding: utf-8 -*-
"""CRC 图表负数与刻度回归（用户反馈「怎么会有负数出现」）：

1. 全正数据排行图：刻度按数量级齐全、无负刻度、标签带设备名。
2. 负差值=计数器重置：对比备注标记、summary 单列计数、warnings 提示，
   排行只排正增长，持续恶化忽略重置日。
3. 走势图：全正 y 轴下限钉 0；负差值橙色标注「重置」，累计线断开。
"""
import json
import math
import tempfile
import time
import unittest
from pathlib import Path

from core.task_engine import TaskEngine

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


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestBarFigureAxis(unittest.TestCase):
    def _rank_df(self):
        import pandas as pd
        # 实测形态：最大值 657 万、最小值 3409，跨 3 个数量级
        vals = [6576999, 1190000, 470000, 88000, 12000, 3409]
        return pd.DataFrame([{
            "设备名称": "A-SJZX-203-C01-N7718-%02d" % (i + 1),
            "接口名称": "Ethernet5/%d" % (45 - i),
            "CRC差值": v, "厂商": "思科",
        } for i, v in enumerate(vals)])

    def test_log_axis_ticks_full_decades_no_negative(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        fig = CrcTrendTool._bar_figure(Figure, self._rank_df(), top_n=20)
        ax = fig.axes[0]
        lo, hi = ax.get_xlim()
        # log10 空间左界钉在最小值数量级（10^3），不拖到负数区
        self.assertGreaterEqual(lo, 0)
        self.assertLessEqual(lo, math.log10(3409))
        self.assertLess(hi, math.log10(6576999) + 1.0)  # 右侧不留大片空白
        fig.canvas.draw()
        tick_labels = [t.get_text() for t in ax.get_xticklabels()]
        for want in ("1千", "1万", "10万", "100万"):
            self.assertIn(want, tick_labels)
        self.assertFalse(any("-" in t for t in tick_labels), tick_labels)
        # 标签带设备尾巴 + 接口名，能分清是哪台设备
        y_labels = [t.get_text() for t in ax.get_yticklabels()]
        self.assertTrue(any("N7718-01" in t and "Eth5/45" in t
                            for t in y_labels), y_labels)
        # 数值标注完整（657万/119万 不被截）
        texts = [t.get_text() for t in ax.texts]
        self.assertIn("658万", texts)
        self.assertIn("119万", texts)

    def test_linear_axis_starts_at_zero(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        import pandas as pd
        rank = pd.DataFrame([
            {"设备名称": "sw1", "接口名称": "GE0/0/1", "CRC差值": 50,
             "厂商": "华为"},
            {"设备名称": "sw2", "接口名称": "GE0/0/2", "CRC差值": 30,
             "厂商": "华为"}])
        fig = CrcTrendTool._bar_figure(Figure, rank, top_n=20,
                                       log_axis=False)
        self.assertEqual(fig.axes[0].get_xlim()[0], 0)


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestNegativeDiffSemantics(unittest.TestCase):
    def _df(self, diffs, todays=None):
        import pandas as pd
        rows = []
        for i, diff in enumerate(diffs):
            rows.append({
                "日期": "2026-12-%02d" % (12 + i),
                "设备名称": "核心-01", "接口名称": "GigabitEthernet0/0/1",
                "今日CRC值": (todays[i] if todays else 1000 + diff),
                "昨日CRC值": 1000, "CRC差值": diff, "厂商": "华为"})
        return pd.DataFrame(rows)

    def test_daily_rank_excludes_reset_negative(self):
        from infra import crc_history as ch
        import pandas as pd
        day = pd.DataFrame([
            {"日期": "2026-12-14", "设备名称": "sw1",
             "接口名称": "GE0/0/1", "今日CRC值": 2000, "昨日CRC值": 1000,
             "CRC差值": 1000, "厂商": "华为"},
            {"日期": "2026-12-14", "设备名称": "sw2",
             "接口名称": "GE0/0/2", "今日CRC值": 10, "昨日CRC值": 900000,
             "CRC差值": -899990, "厂商": "华为"}])
        rank = ch.daily_rank(day, date="2026-12-14", top_n=20)
        # 重置接口绝对值再大也不进增长排行
        self.assertEqual(len(rank), 1)
        self.assertEqual(rank.iloc[0]["设备名称"], "sw1")

    def test_worsening_ignores_reset_day(self):
        from infra import crc_history as ch
        # 增长、重置、增长、增长：忽略重置日后连续增长 3 天
        df = self._df([10, -5000, 20, 30])
        worse = ch.worsening_ifaces(df, min_days=3, top_n=20)
        self.assertIsNotNone(worse)
        self.assertEqual(int(worse.iloc[0]["连续天数"]), 3)
        self.assertEqual(int(worse.iloc[0]["累计增量"]), 60)
        # 差值=0 仍然断链
        df2 = self._df([10, 0, 20, 30])
        self.assertIsNone(ch.worsening_ifaces(df2, min_days=3, top_n=20))

    def test_trend_axis_and_reset_annotation(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        # 全正：y 轴下限钉 0，无负刻度
        fig = CrcTrendTool._trend_figure(
            Figure, self._df([10, 20, 30]), "核心-01",
            "GigabitEthernet0/0/1")
        self.assertEqual(fig.axes[0].get_ylim()[0], 0)
        # 有重置：显示负区 + 「重置」标注 + 累计线在重置日断开（NaN）
        fig = CrcTrendTool._trend_figure(
            Figure, self._df([10, -900, 20],
                             todays=[1010, 110, 130]),
            "核心-01", "GigabitEthernet0/0/1")
        ax1, ax2 = fig.axes[0], fig.axes[1]
        self.assertLess(ax1.get_ylim()[0], 0)
        self.assertIn("重置", [t.get_text() for t in ax1.texts])
        line_y = list(ax2.lines[0].get_ydata())
        self.assertTrue(math.isnan(line_y[1]), line_y)


def _huawei_log(crc1, crc2):
    return ("Huawei VRP Software\n"
            "GigabitEthernet0/0/1 current state : UP\n"
            "  CRC: %d\n"
            "GigabitEthernet0/0/2 current state : UP\n"
            "  CRC: %d\n" % (crc1, crc2))


@unittest.skipUnless(HAS_DEPS, "无 pandas/matplotlib 跳过")
class TestCompareResetMarking(unittest.TestCase):
    def test_reset_remark_summary_warning(self):
        from tools.crc_compare import CrcCompareTool
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            y, t = root / "2026-12-13", root / "2026-12-14"
            y.mkdir(); t.mkdir()
            # 接口1 正常增长，接口2 计数器清零（900000 -> 10）
            (y / "sw1.log").write_text(_huawei_log(100, 900000),
                                       encoding="utf-8")
            (t / "sw1.log").write_text(_huawei_log(160, 10),
                                       encoding="utf-8")
            engine = TaskEngine(output_base=str(root / "output"))
            engine.start(CrcCompareTool(),
                         {"yesterday_dir": str(y), "today_dir": str(t)})
            msgs = _drain(engine)
            data = _summary(engine)
            self.assertEqual(data["tool_summary"]["reset_interfaces"], 1)
            self.assertTrue(any("计数器重置" in w
                                for w in data["warnings"]),
                            data["warnings"])
            rows = [m["payload"]["row"] for m in msgs
                    if m.get("type") == "result"]
            reset = [r for r in rows if r[4] < 0]
            self.assertEqual(len(reset), 1)
            self.assertIn("计数器重置（今日<昨日）", reset[0][6])

    def test_trend_summary_reset_count(self):
        import pandas as pd
        from tools.crc_trend import CrcTrendTool
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            hist = root / "hist"
            for i, (day, diff) in enumerate([("2026-12-13", 10),
                                             ("2026-12-14", -900)]):
                day_dir = hist / ("2026121%d-083000_x" % (3 + i))
                day_dir.mkdir(parents=True)
                pd.DataFrame([
                    {"日期": day, "设备名称": "核心-01",
                     "接口名称": "GigabitEthernet0/0/1",
                     "今日CRC值": 1000 + diff, "昨日CRC值": 1000,
                     "CRC差值": diff, "厂商": "华为"},
                    {"日期": day, "设备名称": "核心-01",
                     "接口名称": "GigabitEthernet0/0/2",
                     "今日CRC值": 1050, "昨日CRC值": 1000,
                     "CRC差值": 50, "厂商": "华为"},
                ]).to_excel(str(day_dir / "result.xlsx"), index=False)
            engine = TaskEngine(output_base=str(root / "output"),
                                save_charts=True)
            engine.start(CrcTrendTool(), {
                "history_dir": str(hist), "show_global": True,
                "show_worsening": False, "show_vendor": False,
                "show_device": False, "show_trend": False,
                "top_n": 20, "log_axis": True})
            _drain(engine)
            data = _summary(engine)
            self.assertEqual(data["tool_summary"]["reset_interfaces"], 1)
            self.assertTrue(any("计数器重置" in w
                                for w in data["warnings"]),
                            data["warnings"])


if __name__ == "__main__":
    unittest.main()
