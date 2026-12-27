from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

if TYPE_CHECKING:
    from .runtime import MnemosAgent


LOGGER = logging.getLogger("mnemos.tray")


class TrayController:
    def __init__(self, api, window, agent: "MnemosAgent"):
        self.api = api
        self.window = window
        self.agent = agent
        self.icon = None

    def start(self) -> None:
        import pystray
        from pystray import Menu, MenuItem

        image = self._make_icon()

        def show(icon=None, item=None):
            self.api.show()

        def hide(icon=None, item=None):
            self.api.hide()

        def open_memory(icon=None, item=None):
            self.api.show()
            try:
                self.window.evaluate_js("window.MnemosUI?.openMemory?.()")
            except Exception:
                LOGGER.exception("Could not open memory panel from tray")

        def toggle_click_through(icon=None, item=None):
            self.api.toggle_click_through()
            if self.icon:
                self.icon.update_menu()

        def toggle_observation(icon=None, item=None):
            current = self.agent.store.get_setting("perception_enabled") == "1"
            self.agent.update_settings({"perception_enabled": not current})
            if self.icon:
                self.icon.update_menu()

        def quit_app(icon=None, item=None):
            try:
                self.api.destroy()
            finally:
                if self.icon:
                    self.icon.stop()

        menu = Menu(
            MenuItem("显示 Mnemos", show, default=True),
            MenuItem("隐藏", hide),
            MenuItem("打开记忆面板", open_memory),
            Menu.SEPARATOR,
            MenuItem(
                lambda item: {
                    "off": "点击穿透：关闭",
                    "auto": "点击穿透：自动（角色热区）",
                    "full": "点击穿透：全开",
                }.get(self.api.click_through_mode, "点击穿透：关闭"),
                toggle_click_through,
            ),
            MenuItem(
                lambda item: (
                    "观察桌面：开"
                    if self.agent.store.get_setting("perception_enabled") == "1"
                    else "观察桌面：关"
                ),
                toggle_observation,
            ),
            Menu.SEPARATOR,
            MenuItem("退出", quit_app),
        )
        self.icon = pystray.Icon("mnemos", image, "Mnemos", menu)
        self.icon.run_detached()

    def stop(self) -> None:
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass
            self.icon = None

    @staticmethod
    def _make_icon() -> Image.Image:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((8, 8, 56, 56), fill=(84, 220, 244, 255))
        draw.ellipse((15, 15, 49, 49), fill=(222, 252, 255, 255))
        draw.ellipse((23, 27, 29, 35), fill=(20, 55, 68, 255))
        draw.ellipse((35, 27, 41, 35), fill=(20, 55, 68, 255))
        draw.arc((25, 36, 39, 46), start=20, end=160, fill=(50, 120, 140, 255), width=2)
        return image