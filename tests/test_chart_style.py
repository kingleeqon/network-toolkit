# -*- coding: utf-8 -*-
"""图表视觉规范（仪表盘风，用户选的 C 样张）+ 走势图区间累计增量口径。

- 累计线不再画 CRC 绝对值平线：从首日差值起只累加正增长，
  重置日断开且不扣减；
- 浅灰底+白卡绘图区、排行前三名红/橙/黄其余蓝、数值加粗；
- 标题左对齐加粗+灰色副标题（导出完整版，GUI 小图不画）；
- 深色模式是深色版仪表盘（深灰底+稍亮绘图区）。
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

    def _hex(self, rgba):
        return "#%02x%02x%02x" % tuple(round(c * 255) for c in rgba[:3])

    def test_bar_style_unified(self):
        from matplotlib.figure import Figure
        from core import chart_style as cs
        from tools.crc_trend import CrcTrendTool
        # rows 是下→上显示序：第 1 名在最后
        rows = [{"iface": "GE0/0/%d" % i, "device": "SW-0%d" % i,
                 "value": v}
                for i, v in enumerate([5, 400, 3000, 20000, 50000], 1)]
        fig = CrcTrendTool._draw_barh(
            Figure, rows, "CRC差值",
            heading=("CRC 差值排行 Top5", "2026-12-14 · 全局接口"))
        ax = fig.axes[0]
        pal = cs.palette()
        self.assertEqual(pal["bg"], "#f1f5f9")
        self.assertEqual(pal["card"], "#ffffff")
        self.assertEqual(pal["primary"], "#3b82f6")
        self.assertEqual(pal["top"], ["#dc2626", "#f97316", "#f59e0b"])
        # 浅灰底 + 白色绘图区卡片，边框浅灰四边都在
        self.assertEqual(self._hex(fig.get_facecolor()), "#f1f5f9")
        self.assertEqual(self._hex(ax.get_facecolor()), "#ffffff")
        for spine in ax.spines.values():
            self.assertTrue(spine.get_visible())
        # 前三名红/橙/黄，其余蓝（patches 顺序与 rows 一致）
        faces = [self._hex(p.get_facecolor()) for p in ax.patches]
        self.assertEqual(faces, ["#3b82f6", "#3b82f6", "#f59e0b",
                                 "#f97316", "#dc2626"])
        # Top3 数值标注加粗，其余不加粗
        weights = [t.get_fontweight() for t in ax.texts]
        self.assertEqual(weights[-3:], ["bold"] * 3)
        self.assertEqual(weights[:2], ["normal"] * 2)
        # heading 挂在图上，导出才画；GUI 小图本身无标题
        self.assertEqual(fig._ntk_heading,
                         ("CRC 差值排行 Top5", "2026-12-14 · 全局接口"))
        self.assertEqual(ax.get_title(), "")
        artists = cs.draw_export_heading(fig)
        texts = [a.get_text() for a in artists]
        self.assertEqual(texts, ["CRC 差值排行 Top5",
                                 "2026-12-14 · 全局接口"])
        self.assertEqual(artists[0].get_fontweight(), "bold")
        self.assertEqual(artists[0].get_ha(), "left")
        for a in artists:
            a.remove()

    def test_rank_subtitle_conclusion_from_data(self):
        from tools.crc_trend import _rank_subtitle
        self.assertEqual(
            _rank_subtitle("2026-12-14", "全局接口", [1187255, 46890, 10]),
            "2026-12-14 · 全局接口 · 第一名是第二名的 25 倍")
        # 算不出结论（差距小/只有一个）就不硬凑
        self.assertEqual(_rank_subtitle("2026-12-14", "全局接口", [100, 90]),
                         "2026-12-14 · 全局接口")
        self.assertEqual(_rank_subtitle("2026-12-14", "全局接口", [100]),
                         "2026-12-14 · 全局接口")

    def test_reset_bar_hatched(self):
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        rows = [{"iface": "GE0/0/1", "device": "SW-01", "value": -5000},
                {"iface": "GE0/0/2", "device": "SW-02", "value": 50000}]
        fig = CrcTrendTool._draw_barh(Figure, rows, "CRC差值")
        ax = fig.axes[0]
        # 重置柱橙+斜纹，与第 2 名橙色区分；标注写清「（重置）」
        self.assertEqual(self._hex(ax.patches[0].get_facecolor()), "#f97316")
        self.assertTrue(ax.patches[0].get_hatch())
        self.assertIn("重置", ax.texts[0].get_text())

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

    def test_vertical_bar_width_narrow_adaptive(self):
        # 用户反馈趋势图/丢包图柱子太粗：按数量自适应 0.32~0.38，
        # 宽图目标少时再按物理宽度封顶，不撑满
        from core import chart_style as cs
        self.assertEqual(cs.bar_width(3), 0.32)
        self.assertEqual(cs.bar_width(5), 0.34)
        self.assertEqual(cs.bar_width(20), 0.38)
        self.assertLess(cs.bar_width(4, 7.2), 0.32)   # 丢包宽图封顶
        self.assertGreaterEqual(cs.bar_width(1, 7.2), 0.12)
        # 走势图 3 天柱宽 0.32 且居中对齐类目
        from matplotlib.figure import Figure
        from tools.crc_trend import CrcTrendTool
        fig = CrcTrendTool._trend_figure(
            Figure, _df([10, 20, 30]), "SW-01", "GE0/0/1")
        patches = fig.axes[0].patches
        self.assertEqual(len(patches), 3)
        for i, p in enumerate(patches):
            self.assertAlmostEqual(p.get_width(), 0.32, places=6)
            self.assertAlmostEqual(p.get_x() + p.get_width() / 2, i,
                                   places=6)
        # 丢包图 4 目标宽图柱宽被封顶，明显窄于旧 0.52
        from ui import ping_chart as pc
        fig2 = pc.new_figure()
        pc.draw_loss(fig2, [("a", 100), ("b", 5), ("c", 0), ("d", 0)])
        widths = [p.get_width() for p in fig2.axes[0].patches]
        self.assertEqual(len(widths), 4)
        self.assertTrue(all(w < 0.32 for w in widths), widths)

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
        # 深色版仪表盘：深灰底 + 稍亮绘图区，不是白底
        self.assertEqual(cs.palette(True)["bg"], "#0f172a")
        self.assertEqual(cs.palette(True)["card"], "#1e293b")
        # 切回浅色重涂已有图：浅灰底
        cs.restyle_figure(fig, False)
        self.assertEqual(
            fig.get_facecolor(),
            tuple(int("#f1f5f9"[i:i + 2], 16) / 255.0
                  for i in (1, 3, 5)) + (1.0,))


if __name__ == "__main__":
    unittest.main()
