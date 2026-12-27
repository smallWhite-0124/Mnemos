from __future__ import annotations

import unittest

from mnemos.app import WindowApi
from mnemos.tray import TrayController


class FakeWindow:
    def __init__(self):
        self.x = 100
        self.y = 200
        self.moves = []
        self.minimized = False
        self.hidden = False

    def move(self, x, y):
        self.x = x
        self.y = y
        self.moves.append((x, y))

    def minimize(self):
        self.minimized = True

    def hide(self):
        self.hidden = True


class WindowApiTests(unittest.TestCase):
    def test_private_native_window_and_move(self):
        api = WindowApi()
        window = FakeWindow()
        api.attach(window)
        self.assertTrue(api.move_by(12, -4))
        self.assertEqual((112, 196), (window.x, window.y))
        self.assertEqual([(112, 196)], window.moves)
        self.assertFalse(hasattr(api, "window"), "native window must stay private for pywebview")
        self.assertTrue(hasattr(api, "_window"))
        api.set_hit_regions(
            [{"left": 50, "top": 40, "right": 250, "bottom": 300}],
            1.0,
        )
        self.assertTrue(api.hit_regions)
        self.assertTrue(api.set_widget_mode(True))
        self.assertEqual("auto", api.click_through_mode)
        self.assertEqual("full", api.toggle_click_through())
        self.assertEqual("off", api.toggle_click_through())
        api.stop()

    def test_tray_icon_asset_is_generated(self):
        image = TrayController._make_icon()
        self.assertEqual((64, 64), image.size)