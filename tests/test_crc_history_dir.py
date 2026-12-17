# -*- coding: utf-8 -*-
"""CRC 趋势手动选历史目录：根/单日/output/项目根四种形态 + 缓存位置。"""
import tempfile
import unittest
from pathlib import Path

try:
    import pandas  # noqa: F401
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False


def _write_result(day_dir, date, device="核心-01", diff=20):
    day_dir = Path(day_dir)
    day_dir.mkdir(parents=True, exist_ok=True)
    import pandas as pd
    df = pd.DataFrame([{
        "日期": date, "设备名称": device, "接口名称": "GigabitEthernet0/0/1",
        "今日CRC值": 100 + diff, "昨日CRC值": 100, "CRC差值": diff,
        "厂商": "华为",
    }])
    df.to_excel(str(day_dir / "result.xlsx"), index=False)
    return day_dir


@unittest.skipUnless(HAS_PANDAS, "无 pandas 跳过")
class TestHistoryDirForms(unittest.TestCase):
    def test_root_with_date_subdirs(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as proj, \
                tempfile.TemporaryDirectory() as hist:
            _write_result(Path(hist) / "20261216-083000_x", "2026-12-16")
            _write_result(Path(hist) / "20261217-083000_x", "2026-12-17")
            df = scan_history(proj, history_dir=hist)
            self.assertEqual(sorted(df["日期"].unique()),
                             ["2026-12-16", "2026-12-17"])
            # 缓存不写进用户目录，写回程序 output
            self.assertEqual(list(Path(hist).rglob(".history_cache*")), [])
            caches = list((Path(proj) / "output" / "crc_compare")
                          .glob(".history_cache_*.json"))
            self.assertEqual(len(caches), 1)

    def test_single_day_dir(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as proj, \
                tempfile.TemporaryDirectory() as hist:
            day = _write_result(Path(hist) / "20261217-083000_x",
                                "2026-12-17")
            df = scan_history(proj, history_dir=str(day))
            self.assertEqual(len(df), 1)
            self.assertEqual(df.iloc[0]["日期"], "2026-12-17")

    def test_output_and_project_root_forms(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as proj:
            _write_result(Path(proj) / "output" / "crc_compare"
                          / "20261217-083000_x", "2026-12-17")
            for selected in (proj, str(Path(proj) / "output"),
                             str(Path(proj) / "output" / "crc_compare")):
                df = scan_history(proj, history_dir=selected)
                self.assertEqual(len(df), 1, selected)

    def test_default_unchanged(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as proj:
            _write_result(Path(proj) / "output" / "crc_compare"
                          / "20261217-083000_x", "2026-12-17")
            df = scan_history(proj)
            self.assertEqual(len(df), 1)
            self.assertTrue((Path(proj) / "output" / "crc_compare"
                             / ".history_cache.json").is_file())

    def test_invalid_dir_clear_error(self):
        from infra.crc_history import resolve_history, scan_history
        with tempfile.TemporaryDirectory() as proj, \
                tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(ValueError) as cm:
                scan_history(proj, history_dir=empty)
            self.assertIn("result.xlsx", str(cm.exception))
            self.assertIn("期望的目录结构", str(cm.exception))
            with self.assertRaises(ValueError):
                resolve_history(proj, str(Path(empty) / "不存在"))

    def test_load_cached_follows_dir_not_default(self):
        from infra.crc_history import load_cached, scan_history
        with tempfile.TemporaryDirectory() as proj, \
                tempfile.TemporaryDirectory() as hist:
            _write_result(Path(proj) / "output" / "crc_compare"
                          / "20261217-083000_x", "2026-12-17",
                          device="默认目录设备")
            _write_result(Path(hist) / "20261217-083000_x", "2026-12-17",
                          device="所选目录设备")
            scan_history(proj)
            scan_history(proj, history_dir=hist)
            self.assertEqual(load_cached(proj).iloc[0]["设备名称"],
                             "默认目录设备")
            self.assertEqual(load_cached(proj, hist).iloc[0]["设备名称"],
                             "所选目录设备")

    def test_datetime_date_column_normalized(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as proj, \
                tempfile.TemporaryDirectory() as hist:
            import datetime
            import pandas as pd
            day = Path(hist) / "20261217-083000_x"
            day.mkdir(parents=True)
            pd.DataFrame([{
                "日期": datetime.datetime(2026, 12, 17),
                "设备名称": "核心-01", "接口名称": "GE0/0/1",
                "今日CRC值": 120, "昨日CRC值": 100, "CRC差值": 20,
                "厂商": "华为",
            }]).to_excel(str(day / "result.xlsx"), index=False)
            df = scan_history(proj, history_dir=hist)
            self.assertEqual(df.iloc[0]["日期"], "2026-12-17")

    def test_options_follow_selected_dir(self):
        from tools import crc_trend
        with tempfile.TemporaryDirectory() as hist:
            _write_result(Path(hist) / "20261216-083000_x", "2026-12-16",
                          device="所选目录设备")
            _write_result(Path(hist) / "20261217-083000_x", "2026-12-17",
                          device="所选目录设备")
            # 同步预热（测试里不等线程）：直接塞 memo 后走 provider
            import threading
            crc_trend.start_preload(history_dir=hist)
            for _ in range(100):
                with crc_trend._OPT_LOCK:
                    ready = hist in crc_trend._OPT_MEMO
                if ready:
                    break
                threading.Event().wait(0.05)
            dates = crc_trend._date_options({"history_dir": hist})
            self.assertIn("2026-12-17", [o["value"] for o in dates])
            devices = crc_trend._device_options({"history_dir": hist})
            self.assertIn("所选目录设备", [o["value"] for o in devices])


if __name__ == "__main__":
    unittest.main()
