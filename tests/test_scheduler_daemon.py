# -*- coding: utf-8 -*-
"""常驻调度（Rust 界面 sidecar）回归：到点触发、单实例、防重复、协议。

时钟和检查间隔都可注入：假时钟推进到触发点、短间隔跑常驻循环，
不用真等 30 秒、不用改系统时间。工具执行用 sys.executable -c
的假命令代替真工具，不连设备。
"""
import io
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

from core.scheduler import SchedulerManager
from core.scheduler_daemon import EXIT_DUPLICATE, run_scheduler_daemon


class _Clock(object):
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _manager(td, clock=None, interval=0.05, **kw):
    sm = SchedulerManager(store_path=Path(td) / "schedules.json",
                          now_fn=clock, check_interval=interval, **kw)
    # 假工具：打印一行就成功退出，不走真工具/真设备
    sm.build_cmd = lambda key: (
        [sys.executable, "-c", "print(\"fake-tool-run\")"], td, None)
    sm.title_of = lambda key: key
    return sm


def _wait(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class TestTickWithFakeClock(unittest.TestCase):
    def test_fires_at_target_not_before(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 7, 0))
            sm = _manager(td, clock)
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            fired = []
            sm.run_now = lambda key, manual=True: fired.append((key, manual)) or (True, "")
            sm._tick(now=datetime(2026, 1, 1, 8, 29))
            self.assertEqual(fired, [])
            sm._tick(now=datetime(2026, 1, 1, 8, 30))
            self.assertEqual(fired, [("demo_scan", False)])

    def test_disabled_and_ran_today_do_not_fire(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 7, 0))
            sm = _manager(td, clock)
            sm.set_schedule("demo_scan", at="08:30", enabled=False, params={})
            fired = []
            sm.run_now = lambda key, manual=True: fired.append(key) or (True, "")
            sm._tick(now=datetime(2026, 1, 1, 9, 0))
            self.assertEqual(fired, [])
            sm.set_schedule("demo_scan", at="08:30", enabled=True)
            clock.now = datetime(2026, 1, 1, 7, 5)  # 配置时刻在触发点前
            sm._record_result("demo_scan", 0, manual=False)
            sm._tick(now=datetime(2026, 1, 1, 9, 0))
            self.assertEqual(fired, [])

    def test_configured_after_target_waits_tomorrow(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 15, 0))
            sm = _manager(td, clock)
            # 15 点配一个 08:30 的任务：今天不补跑
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            fired = []
            sm.run_now = lambda key, manual=True: fired.append(key) or (True, "")
            sm._tick(now=datetime(2026, 1, 1, 15, 1))
            self.assertEqual(fired, [])


class TestClaimToday(unittest.TestCase):
    def test_scheduled_run_claims_before_finish(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 8, 30))
            done = threading.Event()
            sm = _manager(td, clock,
                          on_run_done=lambda *a, **k: done.set())
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            ok, _ = sm.run_now("demo_scan", manual=False)
            self.assertTrue(ok)
            # 触发瞬间就占当日名额：进程崩溃/界面重开不会重复跑
            self.assertTrue(sm.ran_today("demo_scan"))
            self.assertIsNone(sm.get("demo_scan")["last"]["code"])
            # 运行中状态优先显示；占位记录保证重开界面不重复触发
            self.assertTrue("运行中" in sm.status_of("demo_scan")
                            or "已触发" in sm.status_of("demo_scan"))
            self.assertTrue(done.wait(5))
            self.assertEqual(sm.get("demo_scan")["last"]["code"], 0)

    def test_manual_run_does_not_claim(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 8, 30))
            done = threading.Event()
            sm = _manager(td, clock,
                          on_run_done=lambda *a, **k: done.set())
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            ok, _ = sm.run_now("demo_scan", manual=True)
            self.assertTrue(ok)
            self.assertTrue(done.wait(5))
            self.assertFalse(sm.ran_today("demo_scan"))


class TestSingleInstance(unittest.TestCase):
    def test_second_manager_does_not_start_until_first_stops(self):
        with tempfile.TemporaryDirectory() as td:
            m1 = _manager(td)
            m2 = _manager(td)
            try:
                self.assertTrue(m1.start())
                self.assertFalse(m2.start())   # 已有实例负责触发
                m1.stop_all()
                self.assertTrue(m2.start())    # 锁释放后可接管
            finally:
                m1.stop_all()
                m2.stop_all()

    def test_store_lock_waits_for_other_process(self):
        # 常驻进程与一次性管理进程同时改配置：读-改-写要跨进程串行
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "schedules.json"
            ready = Path(td) / "ready"
            child_code = (
                "import time, pathlib;"
                "from core.scheduler import _try_lock_file;"
                'fh = open(%r, "a+b");'
                "assert _try_lock_file(fh);"
                'pathlib.Path(%r).write_text("ok");'
                "time.sleep(0.6)"
            ) % (str(Path(td) / ".schedules-store.lock"), str(ready))
            proc = subprocess.Popen([sys.executable, "-c", child_code])
            try:
                self.assertTrue(_wait(ready.exists))
                sm = _manager(td)
                started = time.time()
                sm.set_schedule("demo_scan", at="08:30", enabled=True)
                self.assertGreaterEqual(time.time() - started, 0.3)
                self.assertTrue(sm.get("demo_scan")["enabled"])
            finally:
                proc.wait(timeout=10)


class _PipeStdin(object):
    """可喂指令的假 stdin：daemon 在线程里阻塞读，测试逐条喂。"""

    def __init__(self):
        self.q = queue.Queue()

    def feed(self, obj):
        self.q.put(json.dumps(obj) + "\n")

    def close(self):
        self.q.put(None)

    def __iter__(self):
        return self

    def __next__(self):
        item = self.q.get()
        if item is None:
            raise StopIteration
        return item


def _events(stdout):
    out = []
    for line in stdout.getvalue().splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("type") == "scheduler":
            out.append(msg["payload"])
    return out


class TestDaemonProtocol(unittest.TestCase):
    def _run_daemon(self, sm):
        stdin, stdout = _PipeStdin(), io.StringIO()
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(
                code=run_scheduler_daemon(stdin=stdin, stdout=stdout,
                                          manager=sm,
                                          heartbeat_seconds=0.2)),
            daemon=True)
        thread.start()
        return stdin, stdout, thread, result

    def test_due_task_fires_once_in_resident_loop(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 7, 0))
            sm = _manager(td, clock, interval=0.05)
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            clock.now = datetime(2026, 1, 1, 8, 29, 59)
            stdin, stdout, thread, result = self._run_daemon(sm)
            try:
                self.assertTrue(_wait(lambda: any(
                    e["event"] == "ready" for e in _events(stdout))))
                # 推进假时钟过触发点，常驻循环应在短间隔内触发
                clock.now = datetime(2026, 1, 1, 8, 30, 1)
                self.assertTrue(_wait(lambda: any(
                    e["event"] == "run_done" and e["key"] == "demo_scan"
                    and e["code"] == 0 for e in _events(stdout))))
                # 再等几轮 tick：一天只跑一次
                time.sleep(0.4)
                dones = [e for e in _events(stdout)
                         if e["event"] == "run_done"]
                self.assertEqual(len(dones), 1)
                self.assertEqual(sm.get("demo_scan")["last"]["code"], 0)
            finally:
                stdin.feed({"cmd": "shutdown"})
                thread.join(timeout=5)
            self.assertEqual(result.get("code"), 0)

    def test_run_now_command_and_eof_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            clock = _Clock(datetime(2026, 1, 1, 7, 0))
            sm = _manager(td, clock)
            sm.set_schedule("demo_scan", at="08:30", enabled=True, params={})
            stdin, stdout, thread, result = self._run_daemon(sm)
            try:
                self.assertTrue(_wait(lambda: any(
                    e["event"] == "ready" for e in _events(stdout))))
                stdin.feed({"cmd": "run_now", "key": "demo_scan"})
                self.assertTrue(_wait(lambda: any(
                    e["event"] == "run_now_result" and e["ok"]
                    for e in _events(stdout))))
                self.assertTrue(_wait(lambda: any(
                    e["event"] == "run_done" for e in _events(stdout))))
                # 手动运行不占当日名额
                self.assertFalse(sm.ran_today("demo_scan"))
            finally:
                stdin.close()   # EOF = 界面关掉，daemon 自己退出
                thread.join(timeout=5)
            self.assertEqual(result.get("code"), 0)

    def test_duplicate_daemon_exits_with_code_3(self):
        with tempfile.TemporaryDirectory() as td:
            m1 = _manager(td)
            m2 = _manager(td)
            self.assertTrue(m1.start())
            try:
                stdout = io.StringIO()
                code = run_scheduler_daemon(stdin=io.StringIO(""),
                                            stdout=stdout, manager=m2)
                self.assertEqual(code, EXIT_DUPLICATE)
                self.assertTrue(any(e["event"] == "duplicate"
                                    for e in _events(stdout)))
            finally:
                m1.stop_all()


class TestBridgeActions(unittest.TestCase):
    def test_daily_config_set_syncs_pipeline_schedule(self):
        from core import bridge_actions
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "schedules.json"
            daily = Path(td) / "daily_config.json"
            orig_sched = bridge_actions._scheduler
            orig_path = bridge_actions._daily_config_path
            bridge_actions._scheduler = lambda: SchedulerManager(
                store_path=store)
            bridge_actions._daily_config_path = lambda: daily
            try:
                result = bridge_actions.dispatch("daily_config_set", {
                    "kv": "daily_time=09:15;auto_enabled=true"})
                self.assertTrue(result["ok"], result)
                entry = SchedulerManager(store_path=store).get("daily_pipeline")
                self.assertTrue(entry["enabled"])
                self.assertEqual(entry["at"], "09:15")
                # 关掉自动执行同步停用
                bridge_actions.dispatch("daily_config_set", {
                    "kv": "daily_time=09:15;auto_enabled=false"})
                entry = SchedulerManager(store_path=store).get("daily_pipeline")
                self.assertFalse(entry["enabled"])
            finally:
                bridge_actions._scheduler = orig_sched
                bridge_actions._daily_config_path = orig_path

    def test_schedule_run_now_one_shot_is_honest_error(self):
        from core import bridge_actions
        result = bridge_actions.dispatch(
            "schedule_run_now", {"key": "demo_scan"})
        self.assertFalse(result["ok"])
        self.assertIn("常驻", result["error"])


if __name__ == "__main__":
    unittest.main()
