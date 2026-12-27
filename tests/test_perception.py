from __future__ import annotations

import unittest
from pathlib import Path

from mnemos.config import load_config
from mnemos.perception import PerceptionService, WorldSnapshot


class PerceptionTests(unittest.TestCase):
    def setUp(self):
        self.service = PerceptionService(load_config())

    def test_douyin_has_readable_label_and_category(self):
        self.assertEqual("抖音", self.service.label("douyin.exe"))
        self.assertEqual("short_video", self.service.classify("douyin.exe"))

    def test_own_electron_window_is_excluded(self):
        own = str((Path.cwd() / "desktop" / "node_modules" / "electron" / "dist" / "electron.exe").resolve())
        self.service._self_paths.add(own.casefold())
        self.assertTrue(self.service._is_self_process(own, "electron.exe"))

    def test_cached_external_window_stays_visible_when_mnemos_has_focus(self):
        self.service._remember_external(
            WorldSnapshot(
                app_label="抖音",
                category="short_video",
                app_name="douyin.exe",
                idle_seconds=1,
            )
        )
        cached = self.service._cached_external(idle_seconds=42)
        self.assertEqual("抖音", cached.app_label)
        self.assertEqual(42, cached.idle_seconds)


if __name__ == "__main__":
    unittest.main()
