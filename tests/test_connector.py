# -*- coding: utf-8 -*-
"""S11 连接层完整性回归（假通道，不连真实设备）。"""
import os
import unittest
from unittest import mock

from infra.connector import (ParamikoSession, TelnetSession,
                             host_key_policy_name)


class _FakeShell:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.sent = []

    def recv_ready(self):
        return bool(self.chunks)

    def recv(self, _n):
        return self.chunks.pop(0)

    def send(self, data):
        self.sent.append(data)


def _paramiko_session(chunks):
    s = ParamikoSession.__new__(ParamikoSession)
    s.shell = _FakeShell(chunks)
    s.paging = ""
    s.last_read_complete = False
    return s


class TestParamikoRead(unittest.TestCase):
    def test_end_marker_missing_raises(self):
        s = _paramiko_session(["hostname core\n".encode(), b""])
        with self.assertRaises((TimeoutError, ConnectionError)):
            s._read(timeout=2, end_marker="!end")

    def test_end_marker_hit_ok(self):
        s = _paramiko_session(["hostname core\n!end\n".encode()])
        text = s._read(timeout=2, end_marker="!end")
        self.assertIn("!end", text)
        self.assertTrue(s.last_read_complete)

    def test_prompt_complete_ok(self):
        s = _paramiko_session([b"uptime 10 days\ncore#"])
        text = s._read(timeout=3)
        self.assertIn("uptime", text)


class _FakeTelnet:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.written = []

    def write(self, data):
        self.written.append(data)

    def read_very_eager(self):
        return self.chunks.pop(0) if self.chunks else b""


class TestTelnetSend(unittest.TestCase):
    def _session(self, chunks, paging=""):
        s = TelnetSession.__new__(TelnetSession)
        s.tn = _FakeTelnet(chunks)
        s.paging = paging
        return s

    def test_hash_in_output_not_truncated(self):
        # 接口描述里的 # 不能当结束符
        s = self._session(["desc # uplink\n".encode("gbk"),
                           "more data\ncore#".encode("gbk")])
        text = s.send("show run", timeout=3)
        self.assertIn("more data", text)

    def test_repeated_paging(self):
        s = self._session([b"page1\n--More--", b"page2\n--More--",
                           b"page3\ncore#"], paging="--More--")
        text = s.send("show run", timeout=3)
        self.assertIn("page3", text)
        self.assertEqual(s.tn.written.count(b" "), 2)

    def test_end_marker_missing_raises(self):
        s = self._session([b"partial\n"])
        with self.assertRaises(TimeoutError):
            s.send("show run", timeout=1, end_marker="!end")

    def test_non_ascii_command_encoded_gbk(self):
        s = self._session([b"ok\ncore#"])
        s.send("显示 状态", timeout=3)
        self.assertEqual(s.tn.written[0],
                         "显示 状态".encode("gb18030") + b"\n")


class TestHostKeyPolicy(unittest.TestCase):
    def test_default_tofu(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(host_key_policy_name(), "tofu")

    def test_env_override(self):
        with mock.patch.dict(os.environ,
                             {"NETWORK_TOOLKIT_HOST_KEY_POLICY": "strict"}):
            self.assertEqual(host_key_policy_name(), "strict")
        with mock.patch.dict(os.environ,
                             {"NETWORK_TOOLKIT_HOST_KEY_POLICY": "bogus"}):
            self.assertEqual(host_key_policy_name(), "tofu")


if __name__ == "__main__":
    unittest.main()
