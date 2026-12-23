# -*- coding: utf-8 -*-
"""多任务定时调度器：每个工具都能各设一个定时点，到点自动执行。

不是 Windows 计划任务，那是命令行备选（`scripts/install_task.bat`）。
这里做的是：应用开着的时候，到点自己跑。

设计要点：
- 一条配置一个工具：`scripts/schedules.json` 里每个 tool_id 一条
  （{"enabled":bool, "at":"HH:MM", "params":{...}, "last":{...}}）；
  复合任务（每日流水线 采集+备份+对比）用特殊 key `daily_pipeline`；
- 执行走子进程：单工具用 `main.py --cli <tool_id> --params-stdin`
  （参数走 stdin JSON，敏感参数不进进程命令行），
  流水线用 `scripts/daily_crc.py --config ...`。子进程崩了不影响界面，
  stdout 直接灌进「运行日志」；
- 每 30 秒校一次时钟：改系统时间、休眠唤醒都不会漏跑；
- 一天只跑一次：靠 last.date 判断，失败也记，避免 30 秒一次的重试风暴；
- 状态可见：running 里记着正在跑的任务与开始时间，界面能显示"运行中 xx（已用时 m:ss）"。
"""
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from core.textio import atomic_write_text, load_json_adaptive
from core.exit_codes import (CLI_PARTIAL, PIPE_BACKUP_FAIL, PIPE_BAD_CONFIG,
                             PIPE_COLLECT_FAIL, PIPE_COMPARE_FAIL,
                             PIPE_DATE_DIR_LACK)

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
STORE_PATH = SCRIPTS_DIR / "schedules.json"
DAILY_CONFIG = SCRIPTS_DIR / "daily_config.json"
PIPELINE_KEY = "daily_pipeline"
CHECK_INTERVAL = 30          # 秒
DAY_KEY = "%Y-%m-%d"


def _try_lock_file(fh):
    """非阻塞独占锁一个已打开文件，拿到返回 True，被别人占着返回 False。

    Windows 用 msvcrt.locking 锁首字节，POSIX 用 flock；锁随进程退出
    自动释放，崩溃不会留死锁。文件内容本身不重要，只当锁的载体。
    """
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, IOError):
        return False


def _unlock_file(fh):
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except (OSError, IOError):
        pass


def parse_at(text):
    """'8:30' / '08：30' → (8, 30)；非法返回 None。"""
    s = str(text or "").strip().replace("：", ":")
    parts = s.split(":")
    if len(parts) != 2:
        return None
    try:
        hh, mm = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh, mm


def format_at(hh, mm):
    return "%02d:%02d" % (hh, mm)


def normalize_at(text, default="08:30"):
    at = parse_at(text)
    return format_at(*at) if at else default


def elapsed_text(seconds):
    """秒 → 'm:ss' 或 'h:mm:ss'。"""
    seconds = int(max(0, seconds))
    if seconds < 3600:
        return "%d:%02d" % (seconds // 60, seconds % 60)
    return "%d:%02d:%02d" % (seconds // 3600, (seconds % 3600) // 60, seconds % 60)


def exit_code_text(code, is_pipeline=False):
    """退出码 → 状态文案（文案定义统一在 core/exit_codes.describe）。

    两套语义见 core/exit_codes.py：
    - 单工具 --cli：0=成功 2=部分失败（跑完带错）1=失败/异常
    - 每日流水线：0=成功 2=日期目录不足 3=采集未成功 4=对比失败 5=配置有误 6=备份失败
    """
    from core.exit_codes import describe
    return describe(code, is_pipeline)


class SchedulerManager(object):
    """管理所有定时任务。"""

    def __init__(self, store_path=None, on_log=None, on_status=None,
                 on_run_done=None, now_fn=None, check_interval=None):
        self.store_path = Path(store_path or STORE_PATH)
        # 时钟和检查间隔可注入：单元测试用假时钟推进到触发点、
        # 用短间隔验常驻循环，不用真等 30 秒或改系统时间
        self._now_fn = now_fn or datetime.now
        self.check_interval = (CHECK_INTERVAL if check_interval is None
                               else max(0.05, float(check_interval)))
        self._instance_lock_fh = None   # 常驻调度单实例锁（start 时拿）
        self._mutate_local = threading.local()
        self.on_log = on_log or (lambda line: None)
        self.on_status = on_status or (lambda info: None)
        # 一次定时运行结束后的完整输出：(key, lines, code, output_dir, run_at)
        self.on_run_done = on_run_done or (lambda *a, **k: None)
        self.running = {}        # key -> {"started": dt, "title": str}
        self._procs = {}
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()          # 保护 running 字典
        self._store_lock = threading.RLock()   # 保护配置文件的读-改-写
        self._reg = None         # Registry 缓存（工具清单运行期不变）
        self._last_read_error = ""  # 配置损坏告警去重（30 秒 tick 不刷屏）

    def _now(self):
        return self._now_fn()

    # ---------- 存储 ----------
    def _read(self):
        try:
            # 容忍记事本 GBK 保存的配置
            data = load_json_adaptive(self.store_path)
        except FileNotFoundError:
            return {}
        except Exception as exc:
            self._read_error("定时配置读取失败（%s），本次按无定时任务处理；"
                             "请检查 %s" % (exc, self.store_path))
            return {}
        if not isinstance(data, dict):
            self._read_error("定时配置结构损坏（应为对象，实际 %s），"
                             "本次按无定时任务处理：%s"
                             % (type(data).__name__, self.store_path))
            return {}
        # 条目不是 dict 的直接剔除并告警，别让一条坏数据拖垮整个 tick
        clean = {}
        for key, item in data.items():
            if isinstance(item, dict):
                clean[key] = item
            else:
                self._read_error("定时条目 %s 结构损坏已忽略" % key)
        return clean

    def _read_error(self, msg):
        if msg != self._last_read_error:
            self._last_read_error = msg
            self._warn(msg)
            try:
                self.on_log("⚠ " + msg)
            except Exception:
                pass

    def _mutate(self, change):
        """读-改-写串行化，返回改后的整份数据。

        daemon tick 线程、每个任务的 worker 线程、GUI 线程都会改配置：
        不加锁时两个「读→改→写」会互相覆盖（丢 last 或丢参数，静默发生）。
        """
        with self._store_lock:
            with self._store_file_lock():
                data = self._read()
                change(data)
                self._write(data)
                return data

    @contextlib.contextmanager
    def _store_file_lock(self):
        """配置读-改-写的跨进程锁。

        Rust 界面的常驻调度进程和一次性管理命令进程会同时改
        schedules.json，只靠进程内锁会互相覆盖（丢 last/丢参数）。
        拿不到锁等最多 5 秒，超时降级为无锁执行并告警，不把操作丢掉。
        同线程嵌套 _mutate 直接放行（flock 按 fd 算，嵌套会自锁）。
        """
        if getattr(self._mutate_local, "depth", 0):
            yield
            return
        fh = None
        locked = False
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(str(self.store_path.parent / ".schedules-store.lock"),
                      "a+b")
            deadline = time.time() + 5.0
            while True:
                if _try_lock_file(fh):
                    locked = True
                    break
                if time.time() >= deadline:
                    self._warn("定时配置跨进程锁等待超时，本次无锁写入")
                    break
                time.sleep(0.05)
        except (OSError, IOError) as exc:
            self._warn("定时配置跨进程锁不可用（%s），本次无锁写入" % exc)
        self._mutate_local.depth = 1
        try:
            yield
        finally:
            self._mutate_local.depth = 0
            if fh is not None:
                if locked:
                    _unlock_file(fh)
                try:
                    fh.close()
                except Exception:
                    pass

    def _write(self, data):
        try:
            # 原子写：崩溃/断电不把 schedules.json 写成半截
            atomic_write_text(self.store_path,
                              json.dumps(data, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        except Exception as exc:
            self._warn("定时配置写入失败：%s" % exc)

    @staticmethod
    def _warn(msg):
        """存储失败不能静默吞掉，至少降级输出到 stderr。"""
        import sys
        print("[WARN] %s" % msg, file=sys.stderr)

    def entries(self):
        """全部定时条目 {key: {...}}。"""
        return self._read()

    def get(self, key):
        return self._read().get(key) or {}

    def set_schedule(self, key, at=None, enabled=None, params=None):
        """设置/更新一个定时任务。"""
        item = {}

        def change(data):
            entry = data.get(key) or {}
            if at is not None:
                entry["at"] = normalize_at(at)
            if enabled is not None:
                entry["enabled"] = bool(enabled)
            if params is not None:
                entry["params"], stripped = self._strip_sensitive(key, params)
                if stripped:
                    entry["params_stripped"] = stripped
                else:
                    entry.pop("params_stripped", None)
            entry.setdefault("at", "08:30")
            entry.setdefault("enabled", False)
            entry.setdefault("params", {})
            # 记录「改时间/改启用」的时刻：刚配的任务不能因今天的触发点已过就补跑
            # （只改参数的自动同步不算配置变更，不更新这个时间）
            if at is not None or enabled is not None:
                entry["updated_at"] = self._now().strftime("%Y-%m-%d %H:%M:%S")
            data[key] = entry
            item.update(entry)

        self._mutate(change)
        self._emit_status()
        return item

    def _strip_sensitive(self, key, params):
        """参数快照落盘前剔除敏感值：schedules.json 是明文文件。

        password 型参数与 password/secret/token 命名的键不落盘；
        credential_ref 这类“凭证引用名”不是秘密，保留（剔了定时必失败）。
        返回 (clean_params, stripped_keys)。
        """
        password_keys = set()
        try:
            tool = self._registry().get(key)
            if tool is not None:
                password_keys = {p.key for p in tool.params
                                 if p.type == "password"}
        except Exception:
            pass
        clean, stripped = {}, []
        for name, value in dict(params or {}).items():
            low = str(name).lower()
            if name in password_keys or any(
                    w in low for w in ("password", "passwd", "secret", "token")):
                stripped.append(name)
            else:
                clean[name] = value
        return clean, stripped

    def remove(self, key):
        self._mutate(lambda data: data.pop(key, None))
        self._emit_status()

    def enabled_entries(self):
        return {k: v for k, v in self._read().items() if v.get("enabled")}

    # ---------- 标题与命令 ----------
    def _registry(self):
        """工具注册表（懒加载缓存）：title_of/build_cmd 高频调用，不再每次全量扫描。"""
        if self._reg is None:
            from core.registry import Registry
            reg = Registry(BASE_DIR / "tools")
            reg.discover()
            self._reg = reg
        return self._reg

    def title_of(self, key):
        if key == PIPELINE_KEY:
            return "每日流水线（采集 + 备份 + 对比）"
        try:
            tool = self._registry().get(key)
            if tool is not None:
                return tool.name
        except Exception:
            pass
        return key

    def build_cmd(self, key):
        """返回 (cmd, cwd, stdin_text)；没有对应任务返回 (None, None, None)。

        工具参数走 stdin 首行 JSON（--params-stdin），不拼进命令行：
        参数快照里可能有 password 型敏感值，argv 同机其他进程可读。
        """
        item = self.get(key)
        if key == PIPELINE_KEY:
            return ([sys.executable, "-u", str(SCRIPTS_DIR / "daily_crc.py"),
                     "--config", str(DAILY_CONFIG)], str(BASE_DIR), None)
        try:
            tool = self._registry().get(key)
        except Exception:
            tool = None
        if tool is None:
            return None, None, None
        cmd = [sys.executable, "-u", str(BASE_DIR / "main.py"),
               "--cli", key, "--params-stdin"]
        # 空字符串是“显式清空该参数”，不能丢（丢了会回填默认值跑错目录）
        params = {name: value for name, value in (item.get("params") or {}).items()
                  if value is not None}
        stdin_text = json.dumps({"cmd": "params", "params": params},
                                ensure_ascii=False) + "\n"
        return cmd, str(BASE_DIR), stdin_text

    # ---------- 时间与状态 ----------
    def next_run_at(self, key):
        item = self.get(key)
        if not item.get("enabled"):
            return None
        at = parse_at(item.get("at")) or (8, 30)
        now = self._now()
        target = now.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
        if self.ran_today(key) or now >= target:
            return target + timedelta(days=1)
        return target

    def ran_today(self, key, now=None):
        last = self.get(key).get("last") or {}
        return last.get("date") == (now or self._now()).strftime(DAY_KEY)

    def is_running(self, key):
        with self._lock:
            return key in self.running

    def running_text(self):
        """正在运行的任务描述；没有则空串。"""
        with self._lock:
            if not self.running:
                return ""
            out = []
            now = self._now()
            for key, info in self.running.items():
                secs = (now - info["started"]).total_seconds()
                out.append("%s（已用时 %s）" % (info.get("title") or key,
                                             elapsed_text(secs)))
            return "　".join(out)

    def status_of(self, key):
        """一行状态文案。"""
        item = self.get(key)
        if self.is_running(key):
            with self._lock:
                info = self.running.get(key) or {}
                started = info.get("started", self._now())
            return "运行中　已用时 %s" % elapsed_text(
                (self._now() - started).total_seconds())
        if not item.get("enabled"):
            return "未启用"
        nxt = self.next_run_at(key)
        when = nxt.strftime("%m-%d %H:%M") if nxt else "-"
        last = item.get("last") or {}
        if last and last.get("date") == self._now().strftime(DAY_KEY):
            if last.get("code") is None:
                return "下次 %s　今天已触发（运行中或上次中断）" % when
            flag = exit_code_text(last.get("code"), is_pipeline=(key == PIPELINE_KEY))
            return "下次 %s　今天已执行：%s" % (when, flag)
        return "下次 %s" % when

    # ---------- 执行 ----------
    def run_now(self, key, manual=True):
        """立即执行一次。返回 (ok, message)。

        manual=True（界面点「立即运行」）不占当日定时名额：
        手动跑完当天到点仍会再跑一次。调度 tick 传 manual=False。
        """
        cmd, cwd, stdin_text = self.build_cmd(key)
        if not cmd:
            return False, "找不到工具「%s」" % key
        with self._lock:
            if key in self.running:
                return False, "「%s」正在执行中" % self.title_of(key)
            self.running[key] = {"started": self._now(),
                                 "title": self.title_of(key)}
        title = self.title_of(key)
        if not manual:
            # 先落「今天已触发」再启动：常驻进程崩溃被界面拉起、
            # 或用户关掉重开界面时，tick 看到 last.date 就不会把
            # 还在跑（已成孤儿）的任务再触发一遍。跑完 _record_result
            # 会用真实退出码覆盖这条占位记录。
            self._claim_today(key)
        self.on_log("▶ 定时任务开始：%s" % title)

        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"  # 子进程 stdin 参数/文件系统一律 UTF-8，不吃 GBK 代码页
        run_at = self._now().strftime("%H:%M")

        def worker():
            code = -1
            lines = []
            out_dir = ""
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.Popen(
                    cmd, cwd=cwd, env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=flags)
                self._procs[key] = proc
                if stdin_text:
                    proc.stdin.write(stdin_text)
                proc.stdin.close()
                for line in proc.stdout:
                    s = line.rstrip()
                    lines.append(s)
                    if len(lines) > 2000:  # 长任务输出封顶，只留尾部
                        del lines[:1000]
                    self.on_log(s)
                    # main.py --cli 结束时打印「结果目录：<路径>」，记下来供
                    # 界面「查看结果」按钮直接打开该次运行的落盘目录
                    if s.startswith("结果目录："):
                        out_dir = s.split("结果目录：", 1)[1].strip()
                code = proc.wait()
            except Exception as exc:
                self.on_log("定时任务启动失败：%s" % exc)
                lines.append("定时任务启动失败：%s" % exc)
            finally:
                self._procs.pop(key, None)
                # 先落结果再清 running：调用方看到「不在运行」时 last 必已写入
                self._record_result(key, code, output_dir=out_dir or None,
                                    manual=manual)
                with self._lock:
                    self.running.pop(key, None)
                self.on_log("■ 定时任务结束：%s（退出码 %d）" % (title, code))
                self._emit_status()
                try:
                    self.on_run_done(key, lines, code, out_dir or None, run_at)
                except Exception:
                    import traceback
                    traceback.print_exc()

        threading.Thread(target=worker, daemon=True).start()
        self._emit_status()
        return True, "已开始执行：%s" % title

    def _claim_today(self, key):
        def change(data):
            entry = data.get(key) or {}
            entry["last"] = {"date": self._now().strftime(DAY_KEY),
                             "at": self._now().strftime("%Y-%m-%d %H:%M:%S"),
                             "code": None, "output_dir": ""}
            data[key] = entry
        self._mutate(change)

    def _record_result(self, key, code, output_dir=None, manual=False):
        def change(data):
            entry = data.get(key) or {}
            record = {"date": self._now().strftime(DAY_KEY),
                      "at": self._now().strftime("%Y-%m-%d %H:%M:%S"),
                      "code": (None if code is None else int(code)),
                      "output_dir": output_dir or ""}
            # 手动运行记 last_manual，不写 last.date——否则手动跑一次
            # 当天定时就被“已执行”吞掉（F9）
            entry["last_manual" if manual else "last"] = record
            data[key] = entry

        self._mutate(change)

    def stop_all(self):
        """停掉调度循环（不杀正在跑的子进程，让它跑完），释放单实例锁。"""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            # _stop.wait 会被 set 立刻唤醒，正常瞬间退出；上限 2 秒
            # 防止 tick 卡住时拖住界面关闭
            thread.join(timeout=2.0)
        self._release_instance_lock()

    def _acquire_instance_lock(self):
        """常驻调度单实例锁：两个界面（或 Rust + Python 界面）同时开着时，
        只许一个进程到点触发，另一个只做配置管理，避免同一任务跑两遍。
        锁文件打不开（目录只读等）时降级放行并告警，不让定时整体失效。
        """
        if self._instance_lock_fh is not None:
            return True
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(str(self.store_path.parent / ".scheduler.lock"), "a+b")
        except (OSError, IOError) as exc:
            self._warn("调度单实例锁不可用（%s），本次不防重复触发" % exc)
            return True
        if not _try_lock_file(fh):
            try:
                fh.close()
            except Exception:
                pass
            return False
        self._instance_lock_fh = fh
        return True

    def _release_instance_lock(self):
        fh, self._instance_lock_fh = self._instance_lock_fh, None
        if fh is not None:
            _unlock_file(fh)
            try:
                fh.close()
            except Exception:
                pass

    # ---------- 生命周期 ----------
    def start(self):
        """启动常驻调度循环。返回 True=本进程负责触发；
        False=已有另一个实例在负责，本进程不重复触发。"""
        if self._thread and self._thread.is_alive():
            return True
        if not self._acquire_instance_lock():
            self.on_log("⚠ 已有另一个程序实例在负责定时触发，"
                        "本实例只做配置管理，不重复执行")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._emit_status()
        return True

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                # 以前静默 pass：调度器每 30 秒崩一次也无人知道，定时形同虚设
                self._read_error("调度 tick 异常：%s" % exc)
            self._stop.wait(self.check_interval)

    def _tick(self, now=None):
        now = now or self._now()
        for key, item in self.enabled_entries().items():
            if self.is_running(key) or self.ran_today(key, now=now):
                continue
            at = parse_at(item.get("at")) or (8, 30)
            target = now.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
            if now < target:
                continue
            # 刚配好的任务（今天的触发点之后才配置/启用）不补跑，留给明天：
            # 否则「15 点配一个 2 点的任务」会立刻触发一次
            if self._configured_after(key, target):
                continue
            self.run_now(key, manual=False)

    def _configured_after(self, key, target):
        """定时项是不是在今天的触发点之后才配置的（配置时刻晚于 target）。"""
        updated = (self.get(key) or {}).get("updated_at") or ""
        if not updated:
            return False
        try:
            return datetime.strptime(updated, "%Y-%m-%d %H:%M:%S") > target
        except ValueError:
            return False

    def _emit_status(self):
        try:
            self.on_status(self.running_text())
        except Exception:
            pass
