# -*- coding: utf-8 -*-
"""ini_utils + session_sync/session_rename 回归（第一批：S2/S3/S4）。

样本全部脱敏：假主机名、文档保留 IP 段（192.0.2.0/24）、假密码串。
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.errors import ConfigError
from infra.ini_utils import (
    backup_ini, extract_field, iter_ini_files, read_ini_with_encoding,
    replace_fields_detailed, write_ini_atomic,
)
from tests.fake_ctx import FakeCtx
from tools.session_rename import SessionRenameTool, _safe_ini_path, _valid_hostname
from tools.session_sync import SessionSyncTool

BASE_INI = (
    'S:"Username"=operator\n'
    'S:"Hostname"=192.0.2.1\n'
    'S:"Password V2"=fake-encrypted-blob\n'
    'S:"Login Script V3"=login.vbs\n'
    'D:"Session Password Saved"=00000001\n'
    'S:"Local Shell Command Pre-connect V2"=echo hi\n'
    'S:"Emulation"=Xterm\n'
    'D:"Send Initial Carriage Return"=00000001\n'
)


class TestIniUtils(unittest.TestCase):
    def test_extract_all_sync_fields(self):
        # S2：6 个同步字段读端必须都能提取（以前 4 个恒为 None）
        for field in ("password", "login_script", "session_password_saved",
                      "pre_connect", "emulation", "initial_cr"):
            self.assertIsNotNone(extract_field(BASE_INI, field), field)
        self.assertEqual(extract_field(BASE_INI, "emulation"), "Xterm")
        self.assertEqual(extract_field(BASE_INI, "initial_cr"), "00000001")

    def test_replace_missing_field_not_appended(self):
        # S3：字段不存在不追加到文件末尾，如实报 missing
        content = 'S:"Hostname"=192.0.2.1\n'
        new, changed, missing = replace_fields_detailed(
            content, {"hostname": "192.0.2.2", "emulation": "VT100"})
        self.assertEqual(changed, ["hostname"])
        self.assertEqual(missing, ["emulation"])
        self.assertNotIn("Emulation", new)
        self.assertIn("192.0.2.2", new)

    def test_replace_preserves_crlf(self):
        content = 'S:"Hostname"=192.0.2.1\r\nS:"Username"=op\r\n'
        new, changed, _ = replace_fields_detailed(content, {"hostname": "192.0.2.9"})
        self.assertEqual(changed, ["hostname"])
        self.assertEqual(new, 'S:"Hostname"=192.0.2.9\r\nS:"Username"=op\r\n')

    def test_replace_rejects_newline_value(self):
        with self.assertRaises(ValueError):
            replace_fields_detailed(BASE_INI, {"hostname": "a\nS:\"Username\"=x"})

    def test_gbk_roundtrip_keeps_encoding(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.ini"
            text = 'S:"Hostname"=192.0.2.1\r\nS:"Description"=中文说明\r\n'
            p.write_bytes(text.encode("gbk"))
            content, enc = read_ini_with_encoding(p)
            self.assertEqual(enc, "gbk")
            new, _, _ = replace_fields_detailed(content, {"hostname": "192.0.2.3"})
            write_ini_atomic(p, new, enc)
            # 写回仍是 GBK 字节，中文未被转码破坏
            self.assertEqual(p.read_bytes().decode("gbk"),
                             'S:"Hostname"=192.0.2.3\r\nS:"Description"=中文说明\r\n')

    def test_write_atomic_encode_error_leaves_original(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.ini"
            p.write_bytes(b"original")
            with self.assertRaises(UnicodeEncodeError):
                write_ini_atomic(p, "中文", "ascii")
            self.assertEqual(p.read_bytes(), b"original")

    def test_iter_ini_skips_backup_and_case_insensitive(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.ini").write_text("x")
            (root / "b.INI").write_text("x")
            (root / "c.Ini").write_text("x")
            (root / "_backup").mkdir()
            (root / "_backup" / "a.ini").write_text("x")
            names = sorted(p.name for p in iter_ini_files(root))
            self.assertEqual(names, ["a.ini", "b.INI", "c.Ini"])

    def test_backup_unique_within_same_second(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.ini"
            p.write_text("v1")
            first = backup_ini(p)
            p.write_text("v2")
            second = backup_ini(p)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_text(), "v1")


class TestSessionSync(unittest.TestCase):
    def _setup(self, td):
        root = Path(td)
        base = root / "base.ini"
        base.write_text(BASE_INI, encoding="utf-8")
        folder = root / "sessions"
        folder.mkdir()
        return base, folder

    def test_sync_all_six_fields(self):
        with tempfile.TemporaryDirectory() as td:
            base, folder = self._setup(td)
            target = folder / "sw1.ini"
            target.write_text(
                'S:"Hostname"=192.0.2.10\nS:"Password V2"=old\n'
                'S:"Login Script V3"=old.vbs\nD:"Session Password Saved"=00000000\n'
                'S:"Local Shell Command Pre-connect V2"=\nS:"Emulation"=VT100\n'
                'D:"Send Initial Carriage Return"=00000000\n', encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionSyncTool().run(
                {"base_file": str(base), "folder": str(folder)}, ctx, ctx.emit)
            text = target.read_text(encoding="utf-8")
            self.assertIn('S:"Emulation"=Xterm', text)
            self.assertIn('D:"Session Password Saved"=00000001', text)
            self.assertIn('D:"Send Initial Carriage Return"=00000001', text)
            self.assertEqual(ctx.result_rows()[0][1], 6)
            self.assertEqual(ctx.result_statuses(), ["OK"])

    def test_missing_target_field_partial_not_silent(self):
        with tempfile.TemporaryDirectory() as td:
            base, folder = self._setup(td)
            target = folder / "sw1.ini"
            target.write_text('S:"Password V2"=old\n', encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionSyncTool().run(
                {"base_file": str(base), "folder": str(folder)}, ctx, ctx.emit)
            row = ctx.result_rows()[0]
            self.assertEqual(row[3], "部分成功")
            self.assertIn("emulation", row[2])
            self.assertEqual(ctx.result_statuses(), ["PARTIAL_OK"])
            # 缺失字段没有被追加进文件
            self.assertNotIn("Emulation", target.read_text(encoding="utf-8"))

    def test_backup_failure_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            base, folder = self._setup(td)
            target = folder / "sw1.ini"
            original = 'S:"Password V2"=old\nS:"Emulation"=VT100\n'
            target.write_text(original, encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            with mock.patch("tools.session_sync.backup_ini", return_value=None):
                SessionSyncTool().run(
                    {"base_file": str(base), "folder": str(folder)}, ctx, ctx.emit)
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(ctx.result_rows()[0][3], "失败")

    def test_no_files_raises_not_success(self):
        with tempfile.TemporaryDirectory() as td:
            base, folder = self._setup(td)
            ctx = FakeCtx(Path(td) / "out")
            with self.assertRaises(ConfigError):
                SessionSyncTool().run(
                    {"base_file": str(base), "folder": str(folder)}, ctx, ctx.emit)


class TestSessionRename(unittest.TestCase):
    def _setup(self, td, manifest_text):
        root = Path(td)
        folder = root / "sessions"
        folder.mkdir()
        manifest = root / "manifest.csv"
        manifest.write_text(manifest_text, encoding="utf-8")
        return folder, manifest

    def test_rename_ok_and_backup(self):
        with tempfile.TemporaryDirectory() as td:
            folder, manifest = self._setup(
                td, "文件名,旧值,新值\nsw1,192.0.2.1,192.0.2.2\n")
            ini = folder / "sw1.ini"
            ini.write_text('S:"Hostname"=192.0.2.1\n', encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionRenameTool().run(
                {"folder": str(folder), "manifest": str(manifest)}, ctx, ctx.emit)
            self.assertIn("192.0.2.2", ini.read_text(encoding="utf-8"))
            self.assertEqual(ctx.result_statuses(), ["OK"])
            self.assertTrue(list((folder / "_backup").glob("*.bak")))

    def test_old_value_mismatch_skips(self):
        with tempfile.TemporaryDirectory() as td:
            folder, manifest = self._setup(
                td, "文件名,旧值,新值\nsw1,192.0.2.99,192.0.2.2\n")
            ini = folder / "sw1.ini"
            ini.write_text('S:"Hostname"=192.0.2.1\n', encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionRenameTool().run(
                {"folder": str(folder), "manifest": str(manifest)}, ctx, ctx.emit)
            self.assertIn("192.0.2.1", ini.read_text(encoding="utf-8"))
            self.assertEqual(ctx.result_rows()[0][3], "失败")
            self.assertIn("不一致", ctx.result_rows()[0][4])

    def test_empty_and_nan_new_value_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            folder, manifest = self._setup(
                td, "文件名,旧值,新值\nsw1,192.0.2.1,\nsw2,192.0.2.1,nan\n")
            for name in ("sw1", "sw2"):
                (folder / ("%s.ini" % name)).write_text(
                    'S:"Hostname"=192.0.2.1\n', encoding="utf-8")
            ctx = FakeCtx(Path(td) / "out")
            SessionRenameTool().run(
                {"folder": str(folder), "manifest": str(manifest)}, ctx, ctx.emit)
            self.assertEqual([r[3] for r in ctx.result_rows()], ["失败", "失败"])
            for name in ("sw1", "sw2"):
                self.assertIn("192.0.2.1",
                              (folder / ("%s.ini" % name)).read_text(encoding="utf-8"))

    def test_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            folder, manifest = self._setup(
                td, "文件名,旧值,新值\n..\\..\\evil,192.0.2.1,192.0.2.2\n")
            ctx = FakeCtx(Path(td) / "out")
            SessionRenameTool().run(
                {"folder": str(folder), "manifest": str(manifest)}, ctx, ctx.emit)
            self.assertEqual(ctx.result_rows()[0][3], "失败")
            self.assertFalse((Path(td).parent / "evil.ini").exists())

    def test_manifest_missing_raises(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "sessions"
            folder.mkdir()
            ctx = FakeCtx(Path(td) / "out")
            with self.assertRaises(ConfigError):
                SessionRenameTool().run(
                    {"folder": str(folder), "manifest": str(Path(td) / "nope.csv")},
                    ctx, ctx.emit)

    def test_safe_path_and_hostname_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            path, err = _safe_ini_path(td, "sw1")
            self.assertEqual(err, "")
            self.assertEqual(path.name, "sw1.ini")
            self.assertNotEqual(_safe_ini_path(td, "../sw1")[1], "")
            self.assertNotEqual(_safe_ini_path(td, "CON")[1], "")
        self.assertTrue(_valid_hostname("192.0.2.1"))
        self.assertTrue(_valid_hostname("core-sw1.example"))
        self.assertFalse(_valid_hostname(""))
        self.assertFalse(_valid_hostname("bad host"))
        self.assertFalse(_valid_hostname("a=b"))


if __name__ == "__main__":
    unittest.main()
