# -*- coding: utf-8 -*-
"""S12：CRC 历史缓存 pickle → JSON，旧 pickle 永不读取。"""
import json
import pickle
import tempfile
import unittest
from pathlib import Path

try:
    import pandas  # noqa: F401
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False


@unittest.skipUnless(HAS_PANDAS, "无 pandas 跳过")
class TestCrcCacheJson(unittest.TestCase):
    def _make_history(self, base):
        day = Path(base) / "output" / "crc_compare" / "20261217-083000_x"
        day.mkdir(parents=True)
        import pandas as pd
        df = pd.DataFrame([{
            "日期": "2026-12-17", "设备名称": "核心-01", "接口名称": "GE0/0/1",
            "今日CRC值": 120, "昨日CRC值": 100, "CRC差值": 20, "厂商": "华为",
        }])
        df.to_excel(str(day / "result.xlsx"), index=False)
        return Path(base) / "output" / "crc_compare"

    def test_scan_writes_json_and_hits_cache(self):
        from infra.crc_history import load_cached, scan_history
        with tempfile.TemporaryDirectory() as d:
            cache_dir = self._make_history(d)
            df = scan_history(d)
            self.assertEqual(len(df), 1)
            self.assertTrue((cache_dir / ".history_cache.json").is_file())
            self.assertFalse((cache_dir / ".history_cache.pkl").exists())
            cached = load_cached(d)
            self.assertEqual(cached.iloc[0]["设备名称"], "核心-01")
            self.assertEqual(int(cached.iloc[0]["CRC差值"]), 20)
            df2 = scan_history(d)  # 命中缓存
            self.assertEqual(len(df2), 1)

    def test_legacy_pickle_never_loaded(self):
        from infra.crc_history import load_cached
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d) / "output" / "crc_compare"
            cache_dir.mkdir(parents=True)
            # 恶意/旧 pickle：即使内容“合法”也不许读
            (cache_dir / ".history_cache.pkl").write_bytes(
                pickle.dumps({"version": 2, "df": "boom"}))
            self.assertIsNone(load_cached(d))

    def test_corrupt_json_cache_rescans(self):
        from infra.crc_history import scan_history
        with tempfile.TemporaryDirectory() as d:
            cache_dir = self._make_history(d)
            (cache_dir / ".history_cache.json").write_text(
                "{坏掉的json", encoding="utf-8")
            df = scan_history(d)
            self.assertEqual(len(df), 1)
            payload = json.loads((cache_dir / ".history_cache.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual(payload["version"], 3)


if __name__ == "__main__":
    unittest.main()
