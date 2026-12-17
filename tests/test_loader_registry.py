# -*- coding: utf-8 -*-
"""F10/F11/F14 回归。"""
import tempfile
import unittest
from pathlib import Path

from infra.device_loader import load_devices


def _csv(td, text, encoding="utf-8"):
    p = Path(td) / "devices.csv"
    p.write_bytes(text.encode(encoding))
    return str(p)


class TestDeviceLoader(unittest.TestCase):
    def test_excel_float_port_and_range(self):
        with tempfile.TemporaryDirectory() as td:
            path = _csv(td, "IP,设备名,厂商,凭证,端口\n"
                            "10.0.0.1,sw1,华为,default,2222.0\n"
                            "10.0.0.2,sw2,华为,default,99999\n")
            devices, errors = load_devices(path)
            self.assertEqual(devices[0].port, 2222)
            self.assertEqual(devices[1].port, 22)  # 非法回默认并告警
            self.assertTrue(any("端口非法" in e for e in errors))

    def test_protocol_normalize_and_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            path = _csv(td, "IP,设备名,厂商,凭证,协议\n"
                            "10.0.0.1,sw1,华为,default,SSH协议\n"
                            "10.0.0.2,sw2,华为,default,Telnet\n"
                            "10.0.0.3,sw3,华为,default,https\n")
            devices, errors = load_devices(path)
            self.assertEqual([d.protocol for d in devices],
                             ["ssh", "telnet"])
            self.assertEqual(devices[1].port, 23)
            self.assertTrue(any("协议不认识" in e for e in errors))

    def test_duplicate_header_warned_first_wins(self):
        with tempfile.TemporaryDirectory() as td:
            path = _csv(td, "IP,IP,设备名,厂商,凭证\n"
                            "10.0.0.1,10.9.9.9,sw1,华为,default\n")
            devices, errors = load_devices(path)
            self.assertEqual(devices[0].ip, "10.0.0.1")
            self.assertTrue(any("重复映射" in e for e in errors))

    def test_dup_ip_conflict_warned(self):
        with tempfile.TemporaryDirectory() as td:
            path = _csv(td, "IP,设备名,厂商,凭证,端口\n"
                            "10.0.0.1,sw1,华为,default,22\n"
                            "10.0.0.1,sw1,华为,default,2222\n")
            devices, errors = load_devices(path)
            self.assertEqual(len(devices), 1)
            self.assertTrue(any("字段冲突" in e for e in errors))

    def test_password_placeholder_kept_enable_cleared(self):
        with tempfile.TemporaryDirectory() as td:
            path = _csv(td, "IP,设备名,厂商,用户名,密码,enable password\n"
                            "10.0.0.1,sw1,华为,admin,None,None\n")
            devices, errors = load_devices(path)
            self.assertEqual(devices[0].password, "None")
            self.assertEqual(devices[0].enable_password, "")
            self.assertTrue(any("占位词" in e for e in errors))


class TestRegistry(unittest.TestCase):
    def test_imported_subclass_not_reregistered(self):
        # demo 工具模块 import 的 BaseTool 子类不应重复注册：
        # 全仓工具 id 唯一且数量与白名单一致
        from core.registry import Registry
        reg = Registry(Path(__file__).parent.parent / "tools")
        reg.discover()
        ids = [t.id for t in reg.tools]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 14)

    def test_category_order(self):
        from core.registry import CATEGORY_ORDER, Registry
        reg = Registry(Path(__file__).parent.parent / "tools")
        reg.discover()
        cats = [t.category for t in reg.tools]
        order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
        self.assertEqual(cats, sorted(cats, key=lambda c: order.get(c, 99)))


class TestVendorProfiles(unittest.TestCase):
    def test_deepcopy_isolation(self):
        from infra.vendor_profiles import get_profile
        profile, matched = get_profile("华为")
        self.assertTrue(matched)
        profile["aliases"] = ["被污染"]
        again, _ = get_profile("华为")
        self.assertNotEqual(again.get("aliases"), ["被污染"])


class TestCredentialStore(unittest.TestCase):
    def test_unsupported_auth_type_rejected(self):
        from infra.credential_store import set_credential
        with self.assertRaises(ValueError):
            set_credential("x", "u", "fake-secret", auth_type="key")

    def test_encryption_status_shape(self):
        from infra.credential_store import encryption_status
        status = encryption_status()
        self.assertIn(status["cipher"], ("dpapi", "fernet", "none"))


if __name__ == "__main__":
    unittest.main()
