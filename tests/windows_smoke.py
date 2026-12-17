# -*- coding: utf-8 -*-
"""Windows 真机冒烟（GitHub Actions windows runner 上跑，也可本地手动跑）。

验证 Linux 上证明不了的事：
- 控制台代码页/默认编码下中文输出不乱码、不崩
- 系统 ping.exe 真实回环出「可达」结果行
- CRC 趋势手动选中文名历史目录能出结果
- DPAPI 凭证加解密（仅 Windows）
"""
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
FAILURES = []


def check(name, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        FAILURES.append(name)
        esc = detail.replace("%", "%25").replace("\n", "%0A")
        print("::error title=SMOKE FAIL %s::%s" % (name, esc[-1000:]))


def run_cli(args, timeout=180):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--cli"] + args,
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout)
    # 子进程输出按 UTF-8 解（程序已把 stdout 摁成 UTF-8）；解不出就是乱码 bug
    out = proc.stdout.decode("utf-8")
    return proc.returncode, out


def result_rows(out):
    m = re.search(r"结果目录：(.+)", out)
    if not m:
        return None, []
    rdir = Path(m.group(1).strip())
    data = json.loads((rdir / "result.json").read_text(encoding="utf-8"))
    return rdir, [item["row"] for item in data.get("items", [])]


def main():
    print("平台: %s | Python %s" % (platform.platform(), sys.version.split()[0]))
    print("默认编码: %s | stdout 编码: %s | 文件系统编码: %s" % (
        sys.getdefaultencoding(), getattr(sys.stdout, "encoding", "?"),
        sys.getfilesystemencoding()))
    print("中文输出测试：网络运维工具箱·巡检资料")

    # 1) 批量 Ping：回环应出「可达」结果行
    try:
        _rc, out = run_cli([
            "ping_check", "target_mode=单主机", "single_target=127.0.0.1",
            "run_mode=指定包数", "packet_count=2"])
        _rdir, rows = result_rows(out)
        verdicts = [r[12] for r in rows]
        check("ping 回环结果行", len(rows) == 1 and verdicts == ["可达"],
              "rows=%r" % (rows,))
    except Exception as exc:
        check("ping 回环结果行", False, repr(exc))

    # 2) CRC 趋势：手动选中文名历史目录（3 天假数据）
    try:
        import pandas as pd
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "巡检资料" / "历史对比"
            for i, (day, diff) in enumerate(
                    [("2026-12-15", 10), ("2026-12-16", 25),
                     ("2026-12-17", 60)]):
                day_dir = hist / ("2026121%d-083000_x" % (5 + i))
                day_dir.mkdir(parents=True)
                pd.DataFrame([{
                    "日期": day, "设备名称": "核心交换机-01",
                    "接口名称": "GigabitEthernet0/0/1",
                    "今日CRC值": 100 + diff, "昨日CRC值": 100,
                    "CRC差值": diff, "厂商": "华为",
                }, {
                    "日期": day, "设备名称": "汇聚交换机-02",
                    "接口名称": "Ten-GigabitEthernet1/0/8",
                    "今日CRC值": 500 + diff * 3, "昨日CRC值": 500,
                    "CRC差值": diff * 3, "厂商": "中兴",
                }]).to_excel(str(day_dir / "result.xlsx"), index=False)
            _rc, out = run_cli([
                "crc_trend", "history_dir=%s" % hist,
                "show_global=true", "show_worsening=true",
                "show_trend=true", "device=核心交换机-01",
                "iface=GigabitEthernet0/0/1"])
            ok = "FAILED" not in out and "历史" in out
            check("crc 趋势选中文目录", ok, out.strip().splitlines()[-1]
                  if out.strip() else "无输出")
    except Exception as exc:
        check("crc 趋势选中文目录", False, repr(exc))

    # 3) DPAPI 凭证加解密（仅 Windows）
    if os.name == "nt":
        try:
            sys.path.insert(0, str(ROOT))
            from infra import credential_store as cs
            blob = cs._dpapi_encrypt("测试密码-p@ss".encode("utf-8"))
            back = cs._dpapi_decrypt(blob)
            check("DPAPI 加解密",
                  back == "测试密码-p@ss".encode("utf-8"))
        except Exception as exc:
            check("DPAPI 加解密", False, repr(exc))
    else:
        print("[SKIP] DPAPI 加解密（非 Windows）")

    print("冒烟结果：%s" % ("全部通过" if not FAILURES
                           else "失败 %r" % FAILURES))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
