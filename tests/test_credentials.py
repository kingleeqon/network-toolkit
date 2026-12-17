# -*- coding: utf-8 -*-
"""凭证明文回归（第一批 S1）：不回传、不进 argv、留空保留原值。

用假的 reversible 加密替身测逻辑（本机无 DPAPI/cryptography），
凭证值全部是编造的 fake-* 字符串。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import infra.credential_store as cs
from core import bridge_actions


def fake_encrypt(plain):
    return "fake", "enc:" + plain[::-1]


def fake_decrypt(cipher, text):
    if not text:
        raise cs.CredentialError("empty")
    return text[4:][::-1]


class CredentialTestBase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        os.environ["NETWORK_TOOLKIT_DATA"] = self._td.name
        self._patches = [
            mock.patch.object(cs, "_encrypt", fake_encrypt),
            mock.patch.object(cs, "_decrypt", fake_decrypt),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._td.cleanup()


class TestCredentialStore(CredentialTestBase):
    def test_meta_has_no_plaintext(self):
        cs.set_credential("default", "operator", "fake-secret",
                          enable="fake-enable", remark="备注")
        meta = cs.list_credential_meta()
        self.assertEqual(len(meta), 1)
        self.assertTrue(meta[0]["has_secret"])
        self.assertTrue(meta[0]["has_enable"])
        blob = json.dumps(meta, ensure_ascii=False)
        self.assertNotIn("fake-secret", blob)
        self.assertNotIn("fake-enable", blob)
        self.assertNotIn("secret", [k for k in meta[0] if k != "has_secret"])
        self.assertNotIn("enable", [k for k in meta[0] if k != "has_enable"])

    def test_empty_secret_refused(self):
        with self.assertRaises(ValueError):
            cs.set_credential("default", "operator", "")

    def test_remark_roundtrip(self):
        cs.set_credential("default", "operator", "fake-secret", remark="核心区")
        self.assertEqual(cs.get_credential("default").remark, "核心区")


class TestBridgeCredentialActions(CredentialTestBase):
    def test_credential_list_no_plaintext(self):
        cs.set_credential("default", "operator", "fake-secret",
                          enable="fake-enable")
        result = bridge_actions.dispatch("credential_list", {})
        self.assertTrue(result["ok"])
        blob = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("fake-secret", blob)
        self.assertNotIn("fake-enable", blob)
        item = result["data"]["items"][0]
        self.assertTrue(item["has_enable"])
        self.assertNotIn("enable", item)

    def test_edit_blank_keeps_secret_and_enable(self):
        cs.set_credential("default", "operator", "fake-secret",
                          enable="fake-enable", auth_type="password",
                          remark="旧备注")
        # 只改用户名，secret/enable 留空，auth/remark 不传
        result = bridge_actions.dispatch("credential_set", {
            "name": "default", "username": "operator2",
            "secret": "", "enable": "",
        })
        self.assertTrue(result["ok"], result)
        cred = cs.get_credential("default")
        self.assertEqual(cred.username, "operator2")
        self.assertEqual(cred.secret, "fake-secret")
        self.assertEqual(cred.enable, "fake-enable")
        self.assertEqual(cred.remark, "旧备注")

    def test_clear_enable_explicit(self):
        cs.set_credential("default", "operator", "fake-secret",
                          enable="fake-enable")
        result = bridge_actions.dispatch("credential_set", {
            "name": "default", "username": "operator",
            "secret": "", "enable": "", "clear_enable": "true",
        })
        self.assertTrue(result["ok"], result)
        cred = cs.get_credential("default")
        self.assertEqual(cred.secret, "fake-secret")
        self.assertEqual(cred.enable, "")

    def test_new_credential_empty_secret_rejected(self):
        result = bridge_actions.dispatch("credential_set", {
            "name": "new-one", "username": "operator",
            "secret": "", "enable": "",
        })
        self.assertFalse(result["ok"])
        self.assertEqual(cs.list_credentials(), [])


class TestParamsStdin(unittest.TestCase):
    def test_parse_params_line(self):
        import main as app_main
        params = app_main._parse_params_line(
            '{"cmd":"params","params":{"secret":"fake-secret","count":"8",'
            '"flag":"true","name":"sw1"}}')
        self.assertEqual(params["secret"], "fake-secret")
        # F8 后解析层不再猜类型，转换由 normalize_params 按 ParamSpec 做
        self.assertEqual(params["count"], "8")
        self.assertEqual(params["flag"], "true")

    def test_scheduler_cmd_has_no_params_in_argv(self):
        from core.scheduler import SchedulerManager
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "schedules.json"
            store.write_text(json.dumps({
                "demo_scan": {"enabled": True, "at": "08:30",
                              "params": {"count": 3, "password": "fake-secret"}},
            }), encoding="utf-8")
            sm = SchedulerManager(store_path=str(store))
            cmd, _cwd, stdin_text = sm.build_cmd("demo_scan")
            self.assertIn("--params-stdin", cmd)
            self.assertNotIn("fake-secret", " ".join(cmd))
            self.assertIn("fake-secret", stdin_text)


if __name__ == "__main__":
    unittest.main()
