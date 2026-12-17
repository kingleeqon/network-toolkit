# -*- coding: utf-8 -*-
"""requirements*.txt 必须纯 ASCII：Windows 上 pip 按 locale 编码读文件，
UTF-8 中文注释在 cp1252/GBK 机器上直接让 pip install 崩掉（Sai 云电脑实测）。"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestRequirementsAscii(unittest.TestCase):
    def test_requirements_files_are_ascii(self):
        for name in ("requirements.txt", "requirements-optional.txt",
                     "requirements-dev.txt"):
            data = (ROOT / name).read_bytes()
            non_ascii = [b for b in data if b > 127]
            self.assertEqual(non_ascii, [], "%s 含非 ASCII 字节" % name)
            # 按 cp1252 与 GBK 都能解码（pip 在两种 Windows locale 下都安全）
            data.decode("cp1252")
            data.decode("gbk")


if __name__ == "__main__":
    unittest.main()
