# -*- coding: utf-8 -*-
"""CI 测试运行器：失败详情打成 GitHub Actions 注解（无需登录即可从 API 读）。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
sys.path.insert(0, str(ROOT))


def _esc(text):
    return (text.replace("%", "%25").replace("\r", "%0D")
            .replace("\n", "%0A"))


def main():
    suite = unittest.TestLoader().discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    for test, tb in list(result.failures) + list(result.errors):
        title = "FAIL %s" % test.id()
        # 注解有长度上限，保留 traceback 尾部（最关键的断言信息）
        print("::error title=%s::%s" % (_esc(title), _esc(tb[-1500:])))
    print("共 %d 个测试，失败 %d，错误 %d，跳过 %d" % (
        result.testsRun, len(result.failures), len(result.errors),
        len(result.skipped)))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
