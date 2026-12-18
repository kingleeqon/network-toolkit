# -*- coding: utf-8 -*-
"""打包脚本在 cp1252 控制台下打印中文不能崩（Release 曾因此失败）。"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestPackageReleaseEncoding(unittest.TestCase):
    def test_script_forces_utf8_output(self):
        src = (ROOT / "scripts" / "package_release.py").read_text(encoding="utf-8")
        self.assertIn("reconfigure", src)
        self.assertIn('encoding="utf-8"', src)

    def test_runs_under_cp1252_stdout(self):
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "package_release.py")],
            capture_output=True, env=env, timeout=30)
        # 无参数应打印用法并以非零退出，但不能是编码崩溃
        self.assertNotIn(b"UnicodeEncodeError", r.stderr)


if __name__ == "__main__":
    unittest.main()
