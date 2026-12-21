"""课件零件包（pptkit，从旧版系统迁来）的测试：搬来的测试是 pytest 写法，这里在 unittest 全套里顺带跑。"""
import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("pytest"), "没有 pytest")
class PptkitTest(unittest.TestCase):
    def test_pptkit_suite_passes(self):
        # 图库测试按默认配置写；别让部署用的开关（WIKIMEDIA_ENABLED 等）从外面带进来
        env = {k: v for k, v in os.environ.items() if k not in {"WIKIMEDIA_ENABLED", "ARASAAC_RESOLUTION", "OPENMOJI_ENABLED",
                                                                  "ARASAAC_ENABLED", "IMAGE_LIBRARY"}}
        out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ROOT / "pptkit/tests")],
                             cwd=ROOT, capture_output=True, text=True, timeout=900, env=env)
        self.assertEqual(out.returncode, 0, out.stdout[-3000:] + out.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
