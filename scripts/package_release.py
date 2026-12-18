# -*- coding: utf-8 -*-
"""把 Release 发布包打成 zip（GitHub Actions 调用，也可本地手动跑）。

用法：python scripts/package_release.py <版本号> <exe路径> [输出zip路径]
例：  python scripts/package_release.py v0.1.0 rust-ui/target/release/network-toolkit-ui.exe

包内结构：network-toolkit-<版本号>/ 下 exe 与 main.py 同目录（Rust UI
按 exe 所在目录找 main.py），附 Python 源码与使用说明。不打包
output/、logs/、.git、tests、docs/images，以及本地定制的
infra/vendor_profiles.json（含现场 IP，只留在本地；包内带脱敏的
vendor_profiles.example.json，程序缺本地版时自动回退用它）。
"""
import sys
import zipfile

# runner 控制台可能是 cp1252，打印中文会 UnicodeEncodeError 把打包步骤判失败
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INCLUDE_FILES = [
    "main.py", "tool_allowlist.json",
    "requirements.txt", "requirements-optional.txt",
    "README.md", "LICENSE",
    "infra/vendor_profiles.example.json",
    "scripts/daily_crc.py", "scripts/daily_config.json",
    "scripts/install_task.bat", "scripts/prune_output.py",
    "scripts/backfill_crc_index.py",
]
INCLUDE_DIRS = ["core", "tools", "infra", "ui"]
EXCLUDE_NAMES = {"__pycache__", "vendor_profiles.json"}

USAGE = """网络运维工具箱 · 使用说明
============================

一、环境要求
- Windows 7/10/11
- Python 3.8.10（安装时勾选 Add Python to PATH）

二、安装依赖（在解压目录打开命令行执行）
    pip install -r requirements.txt

三、启动
- 双击 network-toolkit-ui.exe（Rust 界面），或
- 命令行执行 python main.py（Python 界面）
首次建议先自检：python main.py --selftest

四、说明
- 工具会登录网络设备执行采集命令，请确认已获设备授权，
  优先使用只读账号；凭证用 Windows DPAPI 加密存储。
- 厂商命令配置默认用 infra/vendor_profiles.example.json（脱敏版）；
  需要现场定制时复制为 infra/vendor_profiles.json 再修改，
  本地版优先于默认版。
- 运行结果在 output/，日志在 logs/，均只保存在本机。
- 项目主页：https://github.com/kingleeqon/network-toolkit
  MIT License 开源。
"""


def collect():
    files = []
    for rel in INCLUDE_FILES:
        p = ROOT / rel
        if p.is_file():
            files.append(p)
    for d in INCLUDE_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.is_file() and not (set(p.parts) & EXCLUDE_NAMES) \
                    and p.suffix not in (".pyc", ".log"):
                files.append(p)
    seen, out = set(), []
    for p in files:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    version, exe = argv[1], Path(argv[2])
    if not exe.is_file():
        print("找不到 exe：%s" % exe)
        return 1
    out = Path(argv[3]) if len(argv) > 3 else \
        ROOT / ("network-toolkit-%s-windows.zip" % version)
    top = "network-toolkit-%s" % version
    with zipfile.ZipFile(str(out), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(str(exe), "%s/network-toolkit-ui.exe" % top)
        for p in collect():
            z.write(str(p), "%s/%s" % (top, p.relative_to(ROOT).as_posix()))
        # 使用说明：UTF-8 BOM + CRLF，记事本打开不乱码
        usage = USAGE.replace("\n", "\r\n").encode("utf-8-sig")
        z.writestr("%s/使用说明.txt" % top, usage)
    print("已打包 %s（%.1f MB）" % (out, out.stat().st_size / 1e6))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
