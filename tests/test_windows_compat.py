# -*- coding: utf-8 -*-
"""Windows 兼容模拟回归（第三批编码专项）。

Linux 上没有 GBK 代码页，就手工造 GBK 字节样本走真实读取路径：
清单/配置/设备回显/ping 输出/ini，凡是现场可能以 GBK 出现的输入，
都断言中文不乱码；导出断言 BOM 与公式注入转义；文件名断言
Windows 保留名/大小写碰撞/超长处理。样本全部虚构。
"""
import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.textio import (atomic_write_text, decode_bytes,
                         escape_spreadsheet_cell, load_json_adaptive)
from infra.naming import safe_filename, unique_device_stems, write_text
from ui.dpi import pick_font_family, SANS_CANDIDATES


class TestDecodeAdaptive(unittest.TestCase):
    def test_gbk_bytes(self):
        self.assertEqual(decode_bytes("设备名：核心交换机".encode("gbk")),
                         "设备名：核心交换机")

    def test_utf8_bom_stripped(self):
        self.assertEqual(decode_bytes(b"\xef\xbb\xbf" + "IP,厂商".encode("utf-8")), "IP,厂商")

    def test_gbk_json_config(self):
        # 记事本 ANSI(GBK) 保存的 schedules.json 必须能读
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "schedules.json"
            p.write_bytes(json.dumps({"备注": "每日巡检"},
                                     ensure_ascii=False).encode("gbk"))
            self.assertEqual(load_json_adaptive(p)["备注"], "每日巡检")

    def test_gbk_device_list_csv(self):
        from infra.device_loader import load_devices
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "清单.csv"
            rows = "IP,设备名,厂商,凭证\n10.0.0.1,核心交换机,华为,cred1\n"
            p.write_bytes(rows.encode("gbk"))
            devices, _warn = load_devices(str(p))
            self.assertEqual(devices[0].hostname, "核心交换机")

    def test_gbk_ping_output_decode(self):
        # 中文版 Windows ping 输出是 GBK 字节
        raw = "来自 10.0.0.1 的回复: 时间=3ms TTL=64".encode("gbk")
        text = decode_bytes(raw)
        self.assertIn("时间=3ms", text)

    def test_params_stdin_bytes_utf8_and_gbk(self):
        import main as main_mod
        line = json.dumps({"dir": "D:\\巡检目录"}, ensure_ascii=False)
        got = main_mod._read_params_stdin(io.BytesIO(line.encode("utf-8") + b"\n"))
        self.assertEqual(got["dir"], "D:\\巡检目录")
        got2 = main_mod._read_params_stdin(io.BytesIO(line.encode("gbk") + b"\n"))
        self.assertEqual(got2["dir"], "D:\\巡检目录")


class TestExportEncoding(unittest.TestCase):
    def test_csv_bom_and_formula_escape(self):
        from core.result_writer import export_rows
        with tempfile.TemporaryDirectory() as d:
            out = export_rows([["=cmd|' /C calc'!A0", "中文描述"],
                               ["+SUM(1+1)", "-5"],
                               ["正常设备", 42]],
                              ["设备名", "描述"], Path(d) / "result.csv")
            raw = Path(out).read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # Excel BOM
            rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
            self.assertEqual(rows[1][0], "'=cmd|' /C calc'!A0")
            self.assertEqual(rows[1][1], "中文描述")
            self.assertEqual(rows[2][0], "'+SUM(1+1)")
            self.assertEqual(rows[3][1], "42")  # 数字不转义

    def test_escape_cell_variants(self):
        for bad in ("=1+1", "+1", "-1", "@SUM(A1)", "\t=1+1", "\r=1+1"):
            self.assertTrue(escape_spreadsheet_cell(bad).startswith("'"), bad)
        self.assertEqual(escape_spreadsheet_cell("核心-01"), "核心-01")
        self.assertEqual(escape_spreadsheet_cell(-5), -5)


class TestAtomicWrite(unittest.TestCase):
    def test_replace_retry_on_locked_file(self):
        # 模拟 Windows 目标被 Excel 占用：replace 前两次 PermissionError
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "result.csv"
            p.write_text("旧内容", encoding="utf-8")
            real_replace = os.replace
            calls = {"n": 0}

            def flaky(src, dst):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError(32, "文件被占用")
                return real_replace(src, dst)

            with mock.patch("core.textio.os.replace", flaky), \
                    mock.patch("core.textio.time.sleep", lambda s: None):
                atomic_write_text(p, "新内容", encoding="utf-8")
            self.assertEqual(p.read_text(encoding="utf-8"), "新内容")

    def test_failed_write_keeps_original(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cfg.json"
            p.write_text("原配置", encoding="utf-8")
            with mock.patch("core.textio.os.replace",
                            side_effect=PermissionError(32, "占用")), \
                    mock.patch("core.textio.time.sleep", lambda s: None):
                with self.assertRaises(PermissionError):
                    atomic_write_text(p, "新配置", encoding="utf-8", retries=2)
            self.assertEqual(p.read_text(encoding="utf-8"), "原配置")
            self.assertEqual(list(Path(d).glob("*.tmp")), [])  # 不留临时文件


class TestWindowsFilenames(unittest.TestCase):
    def test_reserved_names(self):
        self.assertEqual(safe_filename("CON"), "CON_")
        self.assertEqual(safe_filename("con.txt"), "con.txt_")
        self.assertEqual(safe_filename("COM1"), "COM1_")
        self.assertEqual(safe_filename("LPT9"), "LPT9_")
        self.assertEqual(safe_filename("CONSOLE"), "CONSOLE")

    def test_illegal_and_trailing(self):
        self.assertEqual(safe_filename('SW/1:核心*?'), "SW_1_核心__")
        self.assertEqual(safe_filename("name. ."), "name")
        self.assertEqual(safe_filename(""), "unknown")

    def test_long_name_truncated(self):
        self.assertLessEqual(len(safe_filename("设" * 300)), 100)

    def test_case_insensitive_collision(self):
        class Dev:
            def __init__(self, ip, host):
                self.ip, self.hostname = ip, host
        devs = [Dev("10.0.0.1", "Core-SW"), Dev("10.0.0.2", "core-sw"),
                Dev("10.0.0.3", "SW/1"), Dev("10.0.0.4", "SW_1")]
        stems = unique_device_stems(devs)
        vals = [stems[id(d)] for d in devs]
        self.assertEqual(len({v.casefold() for v in vals}), 4)
        self.assertEqual(vals[0], "Core-SW")  # 无冲突者命名不变

    def test_archive_write_crlf_utf8_no_bom(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "核心.log"
            write_text(p, "华为设备\n第二行\r\n第三行")
            raw = p.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.decode("utf-8"),
                             "华为设备\r\n第二行\r\n第三行")


class TestFontFallback(unittest.TestCase):
    def test_win7_no_yahei_ui(self):
        got = pick_font_family(["Microsoft YaHei", "SimSun"], SANS_CANDIDATES)
        self.assertEqual(got, "Microsoft YaHei")

    def test_stripped_system(self):
        self.assertEqual(pick_font_family(["simsun"], SANS_CANDIDATES), "simsun")
        self.assertIsNone(pick_font_family(["Arial"], SANS_CANDIDATES))


if __name__ == "__main__":
    unittest.main()
