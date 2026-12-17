# -*- coding: utf-8 -*-
"""图表视觉规范 + 走势图区间累计增量口径（用户评价「好丑」后重做）。

- 累计线不再画 CRC 绝对值平线：从首日差值起只累加正增长，
  重置日断开且不扣减；
- 统一配色/网格/图例无边框/去上右边框；
- 深色模式底色与文字跟随。
"""
import math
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


def _df(diffs, todays=None):
    import pandas as pd
    from infra import crc_history as ch
    todays = todays or [100000 + d for d in diffs]
    rows = []
    for i, (d, t) in enumerate(zip(diffs, todays)):
        rows.append({ch._COL_DATE: "2026-12-%02d" % (10 + i),
                     ch._COL_DEVICE: "SW-01", ch._COL_IFACE: "GE0/0/1",
                     ch._COL_TODAY: t, ch._COL_YESTERDAY: t - d,
                     ch._COL_DIFF: d, "厂商": "华为"})
    return pd.DataFrame(rows)


@unittest.skipUnless(HAS_MPL and HAS_PANDAS, "无 matplotlib/pandas 跳过")
class TestCumulativeIncrement(unittest.TestCase):
    def test_cumulative_is_interval_increment_not_absolute(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        # 绝对值两千多万，差值 10/20/30：累计线应是 10/30/60，不是平线
        fig = CrcTrendTool._trend_figure(
            Figure, _df([10, 20, 30],
                        todays=[25348888, 25348908, 25348938]),
            "SW-01", "GE0/0/1")
        line_y = list(fig.axes[1].lines[0].get_ydata())
        self.assertEqual(line_y, [10.0, 30.0, 60.0])
        self.assertIn("区间累计增量", fig.axes[1].get_ylabel())
        subs = [it["sub"] for it in fig._ntk_hover["items"]]
        self.assertTrue(subs[-1].startswith("区间累计增量 60"), subs)

    def test_reset_day_breaks_line_and_not_deducted(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        fig = CrcTrendTool._trend_figure(
            Figure, _df([10, -900, 20], todays=[1010, 110, 130]),
            "SW-01", "GE0/0/1")
        line_y = list(fig.axes[1].lines[0].get_ydata())
        self.assertEqual(line_y[0], 10.0)
        self.assertTrue(math.isnan(line_y[1]), line_y)
        self.assertEqual(line_y[2], 30.0)   # 重置不扣减，继续累加


@unittest.skipUnless(HAS_MPL, "无 matplotlib 跳过")
class TestChartStyle(unittest.TestCase):
    def tearDown(self):
        from core import chart_style as cs
        cs.set_dark_mode(False)

    def test_bar_style_unified(self):
        from matplotlib.figure import Figure
        from core import chart_style as cs
        from tools.crc_trend import CrcTrendTool
        rows = [{"iface": "GE0/0/1", "device": "SW-01", "value": 50000},
                {"iface": "GE0/0/2", "device": "SW-02", "value": 5}]
        fig = CrcTrendTool._draw_barh(Figure, rows, "CRC差值")
        ax = fig.axes[0]
        self.assertFalse(ax.spines["top"].get_visible())
        self.assertFalse(ax.spines["right"].get_visible())
        # 柱色是沉稳蓝，不是纯红
        face = ax.patches[0].get_facecolor()
        self.assertNotEqual(tuple(round(c, 2) for c in face[:3]),
                            (0.91, 0.30, 0.24))
        self.assertEqual(cs.palette()["primary"], "#4e79a7")

    def test_ping_no_duplicate_title_and_frameless_legend(self):
        from ui import ping_chart as pc
        fig = pc.new_figure()
        pc.draw_latency(fig, [("a", [(1, 0.5), (2, 1.0)]),
                              ("b", [(1, 3.0), (2, 2.0)])])
        ax = fig.axes[0]
        self.assertEqual(ax.get_title(), "")
        legend = ax.get_legend()
        self.assertIsNotNone(legend)
        self.assertFalse(legend.get_frame().get_visible())
        fig2 = pc.new_figure()
        pc.draw_loss(fig2, [("a", 0), ("b", 50)])
        self.assertEqual(fig2.axes[0].get_title(), "")
        self.assertEqual(fig2.axes[0].get_ylim(), (0, 100))

    def test_dark_mode_follows(self):
        from core import chart_style as cs
        from ui import ping_chart as pc
        cs.set_dark_mode(True)
        fig = pc.new_figure()
        pc.draw_latency(fig, [("a", [(1, 0.5), (2, 1.0)])])
        self.assertEqual(
            fig.get_facecolor(),
            tuple(int(cs.palette(True)["bg"][i:i + 2], 16) / 255.0
                  for i in (1, 3, 5)) + (1.0,))
        # 切回浅色重涂已有图
        cs.restyle_figure(fig, False)
        self.assertEqual(fig.get_facecolor(), (1.0, 1.0, 1.0, 1.0))


if __name__ == "__main__":
    unittest.main()
