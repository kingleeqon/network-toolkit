# -*- coding: utf-8 -*-
"""F9 调度器健壮性 + F7 参数同步回归。"""
import json
import tempfile
import unittest
from pathlib import Path

from core.scheduler import SchedulerManager


def _manager(td, logs=None):
    return SchedulerManager(store_path=Path(td) / "schedules.json",
                            on_log=(logs.append if logs is not None
                                    else lambda s: None))


class TestSchedulerRobustness(unittest.TestCase):
    def test_corrupt_config_warns_not_crashes(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            sm = _manager(td, logs)
            Path(td, "schedules.json").write_text("{坏json", encoding="utf-8")
            self.assertEqual(sm.entries(), {})
            self.assertTrue(any("读取失败" in s for s in logs))

    def test_list_config_and_bad_entries(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            sm = _manager(td, logs)
            Path(td, "schedules.json").write_text(
                json.dumps(["不是对象"]), encoding="utf-8")
            self.assertEqual(sm.entries(), {})
            Path(td, "schedules.json").write_text(json.dumps({
                "demo_scan": {"enabled": True, "at": "08:30", "params": {}},
                "bad": "字符串条目",
            }), encoding="utf-8")
            entries = sm.entries()
            self.assertIn("demo_scan", entries)
            self.assertNotIn("bad", entries)
            sm._tick()  # 不崩

    def test_gbk_config_readable(self):
        with tempfile.TemporaryDirectory() as td:
            sm = _manager(td)
            data = {"demo_scan": {"enabled": False, "at": "08:30",
                                  "params": {"note": "每日巡检"}}}
            Path(td, "schedules.json").write_bytes(
                json.dumps(data, ensure_ascii=False).encode("gbk"))
            self.assertEqual(sm.get("demo_scan")["params"]["note"], "每日巡检")

    def test_manual_run_does_not_consume_today(self):
        with tempfile.TemporaryDirectory() as td:
            sm = _manager(td)
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            sm._record_result("demo_scan", 0, manual=True)
            self.assertFalse(sm.ran_today("demo_scan"))
            self.assertIn("last_manual", sm.get("demo_scan"))
            sm._record_result("demo_scan", 0, manual=False)
            self.assertTrue(sm.ran_today("demo_scan"))

    def test_sensitive_params_not_persisted(self):
        with tempfile.TemporaryDirectory() as td:
            sm = _manager(td)
            item = sm.set_schedule("demo_scan", params={
                "count": 3, "password": "fake-secret",
                "api_token": "fake-token", "credential_ref": "default"})
            self.assertNotIn("password", item["params"])
            self.assertNotIn("api_token", item["params"])
            self.assertEqual(item["params"]["credential_ref"], "default")
            raw = Path(td, "schedules.json").read_text(encoding="utf-8")
            self.assertNotIn("fake-secret", raw)
            self.assertNotIn("fake-token", raw)


class TestScheduleParamsSync(unittest.TestCase):
    def test_bridge_schedule_set_with_params_json(self):
        # F7：Rust 传 params_json，归一化后进快照
        from core import bridge_actions
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "schedules.json"
            orig = bridge_actions._scheduler
            bridge_actions._scheduler = lambda: SchedulerManager(
                store_path=store)
            try:
                result = bridge_actions.dispatch("schedule_set", {
                    "key": "demo_scan", "at": "09:00", "enabled": "true",
                    "params_json": json.dumps({"count": "7"}),
                })
            finally:
                bridge_actions._scheduler = orig
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["data"]["params"]["count"], 7)  # 已转 int

    def test_bridge_schedule_set_bad_params_rejected(self):
        from core import bridge_actions
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "schedules.json"
            orig = bridge_actions._scheduler
            bridge_actions._scheduler = lambda: SchedulerManager(
                store_path=store)
            try:
                result = bridge_actions.dispatch("schedule_set", {
                    "key": "demo_scan", "at": "09:00", "enabled": "true",
                    "params_json": json.dumps({"count": "不是数字"}),
                })
            finally:
                bridge_actions._scheduler = orig
            self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
