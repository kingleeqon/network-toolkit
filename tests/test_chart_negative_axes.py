# -*- coding: utf-8 -*-
"""Ping/CRC 趋势图表不许出现负数刻度（用户实测反馈）。

延迟/丢包/累计都是非负量：小延迟自动定界会把 y 轴拖到负数区，
刻度出现负数，用户以为测出了负延迟。全正/全零/单点/空数据
逐个断言轴下限 >= 0；真负差值（计数器重置）才显示负区。
"""
import unittest

try:
    import matplotlib  # noqa: F401
    HAS_MPL = True
except ImportError:
    HAS_MPL = False
try:
    import pandas  # noqa: F401
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False


def _ticks_nonneg(ax, axis="y"):
    fig = ax.figure
    fig.canvas.draw()
    ticks = ax.get_yticks() if axis == "y" else ax.get_xticks()
    return all(t >= 0 for t in ticks)


@unittest.skipUnless(HAS_MPL, "无 matplotlib 跳过")
class TestPingChartAxes(unittest.TestCase):
    def setUp(self):
        from ui import ping_chart
        self.pc = ping_chart

    def test_latency_small_rtt_no_negative_axis(self):
        fig = self.pc.new_figure()
        self.pc.draw_latency(fig, [("127.0.0.1", [(1, 0.5), (2, 0.5), (3, 1.0)])])
        ax = fig.axes[0]
        self.assertEqual(ax.get_ylim()[0], 0)
        self.assertEqual(ax.get_xlim()[0], 0)
        self.assertTrue(_ticks_nonneg(ax, "y"))
        self.assertTrue(_ticks_nonneg(ax, "x"))

    def test_latency_zero_single_empty(self):
        for raw in ([("a", [(1, 0.0)])], [("a", [(1, 0.5)])], [], [("a", [])]):
            fig = self.pc.new_figure()
            self.pc.draw_latency(fig, raw)
            ax = fig.axes[0]
            self.assertGreaterEqual(ax.get_ylim()[0], 0, raw)
            self.assertGreater(ax.get_ylim()[1], ax.get_ylim()[0], raw)
            self.assertGreaterEqual(ax.get_xlim()[0], 0, raw)

    def test_latency_negative_data_clamped(self):
        fig = self.pc.new_figure()
        self.pc.draw_latency(fig, [("a", [(1, -5.0), (2, 3.0)])])
        ax = fig.axes[0]
        self.assertEqual(ax.get_ylim()[0], 0)
        ys = list(ax.lines[0].get_ydata())
        self.assertTrue(all(y >= 0 for y in ys), ys)

    def test_loss_clamped_0_100(self):
        fig = self.pc.new_figure()
        self.pc.draw_loss(fig, [("a", -20.0), ("b", 150.0), ("c", 50.0)])
        ax = fig.axes[0]
        self.assertEqual(ax.get_ylim(), (0, 100))
        heights = [p.get_height() for p in ax.patches]
        self.assertTrue(all(0 <= h <= 100 for h in heights), heights)
        fig2 = self.pc.new_figure()
        self.pc.draw_loss(fig2, [])
        self.assertEqual(fig2.axes[0].get_ylim(), (0, 100))

    def test_detail_no_negative_axis(self):
        from infra.ping_runner import PingResult, PingTarget
        res = PingResult(target=PingTarget(raw="127.0.0.1", ip="127.0.0.1"),
                         sent=2, received=2, loss_pct=-1.0, jitter=-2.0,
                         rtt_avg=-0.5, series=[(1, -1.0), (2, 0.5)])
        fig = self.pc.new_figure()
        self.pc.draw_detail(fig, res)
        ax = fig.axes[0]
        self.assertEqual(ax.get_ylim()[0], 0)
        self.assertEqual(ax.get_xlim()[0], 0)
        # 仪表盘风标题左对齐加粗，统计行在左标题里
        self.assertNotIn("-", ax.get_title(loc="left").split("丢包")[1])


class TestPingParseClamp(unittest.TestCase):
    def test_negative_rtt_not_in_result(self):
        from infra.ping_runner import (PingResult, PingTarget,
                                       parse_ping_rtts, summarize)
        # 负延迟回显不认作回包；统计回填把负值钳 0
        self.assertEqual(parse_ping_rtts("time=-5ms"), [])
        self.assertEqual(parse_ping_rtts("时间=3ms"), [3.0])
        res = PingResult(target=PingTarget(ip="127.0.0.1"), sent=2)
        summarize(res, [(1, -4.0), (2, 6.0)])
        self.assertEqual(res.rtt_min, 0.0)
        self.assertGreaterEqual(res.jitter, 0)
        self.assertTrue(0 <= res.loss_pct <= 100)
        self.assertTrue(all(r >= 0 for _, r in res.series))

    def test_chartdata_ping_clamped_crc_kept(self):
        from core.chart_data import to_chartdata
        data = to_chartdata({"key": "ping_latency", "title": "t", "raw": {
            "series": [("a", [(1, -5.0), (2, 3.0)])], "no_reply": []}})
        pts = data["series"][0]["points"]
        self.assertTrue(all(p[0] >= 0 and p[1] >= 0 for p in pts), pts)
        loss = to_chartdata({"key": "ping_loss", "title": "t",
                             "raw": [("a", -10.0), ("b", 120.0)]})
        self.assertTrue(all(0 <= v <= 100 for v in loss["values"]))


@unittest.skipUnless(HAS_MPL and HAS_PANDAS, "无 matplotlib/pandas 跳过")
class TestCrcTrendAxes(unittest.TestCase):
    def _df(self, diffs, todays=None):
        import pandas as pd
        from infra import crc_history as ch
        todays = todays or [100 + d for d in diffs]
        rows = []
        for i, (d, t) in enumerate(zip(diffs, todays)):
            rows.append({ch._COL_DATE: "2026-12-%02d" % (10 + i),
                         ch._COL_DEVICE: "SW-01", ch._COL_IFACE: "GE0/0/1",
                         ch._COL_TODAY: t, ch._COL_YESTERDAY: t-d, ch._COL_DIFF: d, "厂商": "华为"})
            rows.append({ch._COL_DATE: "2026-12-%02d" % (10 + i),
                         ch._COL_DEVICE: "SW-01", ch._COL_IFACE: "GE0/0/2",
                         ch._COL_TODAY: 50 + d, ch._COL_YESTERDAY: 50, ch._COL_DIFF: d, "厂商": "华为"})
        return pd.DataFrame(rows)

    def test_trend_and_compare_all_positive(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        df = self._df([10, 20, 30])
        fig = CrcTrendTool._trend_figure(Figure, df, "SW-01", "GE0/0/1")
        for ax in fig.axes:
            self.assertGreaterEqual(ax.get_ylim()[0], 0)
            self.assertTrue(_ticks_nonneg(ax, "y"))
        fig2 = CrcTrendTool._compare_figure(
            Figure, df, "SW-01", ["GE0/0/1", "GE0/0/2"])
        self.assertGreaterEqual(fig2.axes[0].get_ylim()[0], 0)
        self.assertTrue(_ticks_nonneg(fig2.axes[0], "y"))

    def test_trend_all_zero(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        df = self._df([0, 0, 0], todays=[0, 0, 0])
        fig = CrcTrendTool._trend_figure(Figure, df, "SW-01", "GE0/0/1")
        for ax in fig.axes:
            self.assertGreaterEqual(ax.get_ylim()[0], 0)
            self.assertGreater(ax.get_ylim()[1], ax.get_ylim()[0])
        fig2 = CrcTrendTool._compare_figure(
            Figure, df, "SW-01", ["GE0/0/1", "GE0/0/2"])
        self.assertGreaterEqual(fig2.axes[0].get_ylim()[0], 0)

    def test_trend_reset_shows_negative_only_then(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        df = self._df([100, -90, 10], todays=[200, 10, 20])
        fig = CrcTrendTool._trend_figure(Figure, df, "SW-01", "GE0/0/1")
        self.assertLess(fig.axes[0].get_ylim()[0], 0)   # 差值轴显示负区
        self.assertGreaterEqual(fig.axes[1].get_ylim()[0], 0)  # 累计轴钉 0
        texts = [t.get_text() for t in fig.axes[0].texts]
        self.assertIn("重置", texts)

    def test_ranking_and_worsen_axes(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        for rows in ([{"iface": "GE0/0/1", "device": "SW-01", "value": 5},
                      {"iface": "GE0/0/2", "device": "SW-02", "value": 50000}],
                     [{"iface": "GE0/0/1", "device": "SW-01", "value": 0}],
                     [{"iface": "GE0/0/1", "device": "SW-01", "value": 7}]):
            fig = CrcTrendTool._draw_barh(Figure, rows, "CRC差值")
            ax = fig.axes[0]
            self.assertTrue(_ticks_nonneg(ax, "x"), rows)


if __name__ == "__main__":
    unittest.main()
