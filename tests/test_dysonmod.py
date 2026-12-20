"""戴森球一键应用插件：安装 + 请求 / 状态文件协议。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import dysonmod  # noqa: E402


class DysonModTest(unittest.TestCase):
    def test_plugin_resource_exists(self):
        src = dysonmod._resource_dll()
        self.assertIsNotNone(src)
        self.assertEqual(src.name, "DSPMDysonApply.dll")
        self.assertTrue(src.stat().st_size > 4000)

    def test_install_and_detect(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "game"
            with mock.patch.object(dysonmod, "_r2modman_plugin_dirs", return_value=[]):
                self.assertFalse(dysonmod.is_plugin_installed(game))
                dsts = dysonmod.install_plugin(game)
                dst = game / "BepInEx" / "plugins" / "DSPMDysonApply" / "DSPMDysonApply.dll"
                self.assertEqual(dsts, [dst])
                self.assertTrue(dst.is_file())
                self.assertTrue(dysonmod.is_plugin_installed(game))
                self.assertEqual(dst.read_bytes()[:2], b"MZ")
                # 重复装（覆盖）没问题
                dysonmod.install_plugin(game)

    def test_request_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            dysonmod.set_apply_dir(Path(td) / "dyson_apply")
            self.addCleanup(dysonmod.set_apply_dir, None)
            ts = dysonmod.write_apply_request('DYBP:0,1,2,1,0"abc"XYZ', "测试球")
            req = json.loads(dysonmod.request_path().read_text(encoding="utf-8"))
            self.assertEqual(req["ts"], ts)
            self.assertEqual(req["code"], 'DYBP:0,1,2,1,0"abc"XYZ')
            self.assertEqual(req["name"], "测试球")
            ts2 = dysonmod.write_apply_request("second")
            self.assertNotEqual(ts, ts2)

            # 插件写状态 → app 读
            sp = dysonmod.status_path()
            sp.write_text(json.dumps({"ts": ts2, "state": "ok", "message": "已应用"}),
                          encoding="utf-8")
            st = dysonmod.read_apply_status()
            self.assertEqual(st["state"], "ok")
            self.assertEqual(st["ts"], ts2)

            # 没文件时 None
            sp.unlink()
            self.assertIsNone(dysonmod.read_apply_status())


if __name__ == "__main__":
    unittest.main(verbosity=2)
