from __future__ import annotations

import argparse
import logging
import threading
import time
import webbrowser

from .config import load_config
from .server import create_server

LOGGER = logging.getLogger("mnemos.window")


class WindowApi:
    """Native window controls plus automatic click-through hit testing."""

    def __init__(self):
        self._window = None
        self.click_through = False
        self.click_through_mode = "off"  # off / auto / full
        self._hit_regions: list[dict[str, float]] = []
        self._device_pixel_ratio = 1.0
        self._viewport_size = (430.0, 680.0)
        self._state_lock = threading.RLock()
        self._poll_stop = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._interaction_lock = False
        self._drag_active = False
        self._left_was_down = False
        self._drag_origin_window: tuple[int, int] | None = None
        self._drag_origin_cursor: tuple[int, int] | None = None

    @property
    def hit_regions(self) -> list[dict[str, float]]:
        with self._state_lock:
            return list(self._hit_regions)

    def attach(self, window) -> None:
        self._window = window
        self._poll_stop.clear()
        self._poll_thread = threading.Thread(
            target=self._poll_loop,
            name="mnemos-hit-test",
            daemon=True,
        )
        self._poll_thread.start()

    def stop(self) -> None:
        self._poll_stop.set()
        if self._poll_thread:
            self._poll_thread.join(timeout=1)
        self._poll_thread = None

    def move_by(self, dx: float, dy: float) -> bool:
        if self._window is None:
            return False
        try:
            x = int(self._window.x + float(dx))
            y = int(self._window.y + float(dy))
            self._window.move(x, y)
            return True
        except Exception:
            return False

    def _pointer_snapshot(self) -> dict | None:
        hwnd = self._hwnd()
        if not hwnd:
            return None
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            point = wintypes.POINT()
            origin = wintypes.POINT(0, 0)
            client = wintypes.RECT()
            window = wintypes.RECT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return None
            if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
                return None
            if not user32.GetClientRect(hwnd, ctypes.byref(client)):
                return None
            if not user32.GetWindowRect(hwnd, ctypes.byref(window)):
                return None
            with self._state_lock:
                regions = list(self._hit_regions)
                viewport_width, viewport_height = self._viewport_size
            client_width = max(1, client.right - client.left)
            client_height = max(1, client.bottom - client.top)
            local_x = (point.x - origin.x) / (client_width / viewport_width)
            local_y = (point.y - origin.y) / (client_height / viewport_height)
            inside = any(
                region["left"] <= local_x <= region["right"]
                and region["top"] <= local_y <= region["bottom"]
                for region in regions
            )
            inside_drag = any(
                region.get("drag")
                and region["left"] <= local_x <= region["right"]
                and region["top"] <= local_y <= region["bottom"]
                for region in regions
            )
            return {
                "point": (point.x, point.y),
                "window": (window.left, window.top),
                "inside": inside,
                "inside_drag": inside_drag,
                "local": (local_x, local_y),
                "left_down": bool(user32.GetAsyncKeyState(0x0001) & 0x8000),
            }
        except Exception:
            return None

    def refresh_transparency(self) -> bool:
        """Refresh WebView2 transparency after CoreWebView2 initialization."""
        if self._window is None:
            return False
        try:
            from System import Action
            from System.Drawing import Color

            native = self._window.native
            webview = getattr(native, "webview", None)
            if webview is None:
                webview = getattr(getattr(native, "browser", None), "webview", None)
            if webview is None:
                return False

            def apply_transparency() -> None:
                transparent_key = Color.FromArgb(255, 255, 0, 0)
                native.BackColor = transparent_key
                native.TransparencyKey = transparent_key
                webview.DefaultBackgroundColor = Color.Transparent
                webview.Invalidate()

            native.Invoke(Action(apply_transparency))
            LOGGER.debug("Refreshed WebView2 transparent background")
            return True
        except Exception:
            LOGGER.exception("Failed to refresh WebView2 transparency")
            return False

    def minimize(self) -> bool:
        if self._window is None:
            return False
        self._window.minimize()
        return True

    def hide(self) -> bool:
        if self._window is None:
            return False
        self._window.hide()
        return True

    def show(self) -> bool:
        if self._window is None:
            return False
        self._window.show()
        try:
            self._window.restore()
            self._window.on_top = True
        except Exception:
            pass
        return True

    def destroy(self) -> bool:
        if self._window is None:
            return False
        self.stop()
        self._window.destroy()
        return True

    def _hwnd(self) -> int | None:
        if self._window is None:
            return None
        try:
            native = self._window.native
            if hasattr(native, "Handle"):
                handle = native.Handle
            elif hasattr(native, "winId"):
                handle = native.winId()
            else:
                return None
            return int(handle.ToInt64() if hasattr(handle, "ToInt64") else handle)
        except Exception:
            return None

    def set_widget_mode(self, enabled: bool = True) -> bool:
        self.click_through_mode = "auto" if enabled else "off"
        LOGGER.debug("Widget mode=%s click_through_mode=%s", enabled, self.click_through_mode)
        self._evaluate_click_through()
        return bool(enabled)

    def set_interaction_lock(self, locked: bool) -> bool:
        self._interaction_lock = bool(locked)
        self._apply_click_through(False if self._interaction_lock else self.click_through)
        if not self._interaction_lock:
            self._evaluate_click_through()
        return self._interaction_lock

    def set_click_through_mode(self, mode: str) -> str:
        if mode not in {"off", "auto", "full"}:
            mode = "off"
        self.click_through_mode = mode
        self._evaluate_click_through()
        return self.click_through_mode

    def set_hit_regions(
        self,
        regions,
        device_pixel_ratio: float = 1.0,
        viewport_width: float | None = None,
        viewport_height: float | None = None,
    ) -> bool:
        cleaned: list[dict[str, float]] = []
        if isinstance(regions, list):
            for region in regions[:40]:
                if not isinstance(region, dict):
                    continue
                try:
                    left = float(region["left"])
                    top = float(region["top"])
                    right = float(region["right"])
                    bottom = float(region["bottom"])
                except (KeyError, TypeError, ValueError):
                    continue
                if right > left and bottom > top:
                    cleaned.append({"left": left, "top": top, "right": right, "bottom": bottom, "drag": bool(region.get("drag", False))})
        with self._state_lock:
            self._hit_regions = cleaned
            self._device_pixel_ratio = max(0.5, min(float(device_pixel_ratio or 1.0), 4.0))
            self._viewport_size = (
                max(1.0, float(viewport_width or 430.0)),
                max(1.0, float(viewport_height or 680.0)),
            )
        LOGGER.debug("Hit regions=%s viewport=%s dpr=%.2f", cleaned, self._viewport_size, self._device_pixel_ratio)
        self._evaluate_click_through()
        return True

    def set_click_through(self, enabled: bool | None = None) -> bool:
        if enabled is None:
            enabled = not self.click_through
        self.click_through_mode = "full" if enabled else "off"
        self._apply_click_through(bool(enabled))
        return self.click_through

    def toggle_click_through(self) -> str:
        cycle = {"off": "auto", "auto": "full", "full": "off"}
        self.click_through_mode = cycle.get(self.click_through_mode, "off")
        self._evaluate_click_through()
        return self.click_through_mode

    def _evaluate_click_through(self) -> None:
        if self.click_through_mode == "off":
            self._apply_click_through(False)
            return
        if self.click_through_mode == "full":
            self._apply_click_through(True)
            return
        snapshot = self._pointer_snapshot()
        if snapshot:
            self._apply_click_through(not snapshot["inside"])
    def _apply_click_through(self, enabled: bool) -> None:
        if self.click_through == enabled:
            return
        hwnd = self._hwnd()
        if not hwnd:
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            gwl_exstyle = -20
            ws_ex_transparent = 0x00000020
            ws_ex_layered = 0x00080000
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            style |= ws_ex_layered
            if enabled:
                style |= ws_ex_transparent
            else:
                style &= ~ws_ex_transparent
            user32.SetWindowLongW(hwnd, gwl_exstyle, style)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
            self.click_through = bool(enabled)
        except Exception:
            return

    def _poll_loop(self) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        while not self._poll_stop.wait(0.016):
            try:
                snapshot = self._pointer_snapshot()
                if not snapshot:
                    continue
                left_down = bool(snapshot["left_down"])
                if left_down and not self._left_was_down:
                    LOGGER.debug("Mouse down snapshot=%s", snapshot)
                if (
                    left_down
                    and not self._left_was_down
                    and snapshot["inside"]
                    and self.click_through_mode != "full"
                ):
                    self._interaction_lock = True
                    self._apply_click_through(False)
                    if snapshot["inside_drag"]:
                        self._drag_active = True
                        self._drag_origin_window = snapshot["window"]
                        self._drag_origin_cursor = snapshot["point"]

                if self._drag_active and left_down and self._drag_origin_window and self._drag_origin_cursor:
                    x = self._drag_origin_window[0] + snapshot["point"][0] - self._drag_origin_cursor[0]
                    y = self._drag_origin_window[1] + snapshot["point"][1] - self._drag_origin_cursor[1]
                    hwnd = self._hwnd()
                    if hwnd:
                        user32.SetWindowPos(
                            hwnd,
                            0,
                            int(x),
                            int(y),
                            0,
                            0,
                            0x0001 | 0x0004 | 0x0010,
                        )

                if self._drag_active and not left_down:
                    self._drag_active = False
                    self._drag_origin_window = None
                    self._drag_origin_cursor = None

                if not left_down and self._left_was_down:
                    self._interaction_lock = False

                if not self._interaction_lock:
                    if self.click_through_mode == "full":
                        self._apply_click_through(True)
                    elif self.click_through_mode == "off":
                        self._apply_click_through(False)
                    else:
                        self._apply_click_through(not snapshot["inside"])
                self._left_was_down = left_down
            except Exception:
                pass
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Mnemos as a desktop companion")
    parser.add_argument("--browser", action="store_true", help="Open the UI in the default browser")
    parser.add_argument("--config", default=None)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.debug:
        logging.getLogger("pywebview").setLevel(logging.CRITICAL)
    else:
        logging.getLogger('mnemos').setLevel(logging.DEBUG)
    server = create_server(config)
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    thread = threading.Thread(target=server.serve_forever, name="mnemos-http", daemon=True)
    thread.start()

    try:
        if args.browser:
            webbrowser.open(url)
            print(f"Mnemos is running at {url}. Press Ctrl+C to stop.")
            while thread.is_alive():
                time.sleep(0.5)
            return 0

        try:
            import webview
        except ImportError:
            print("pywebview is not installed. Falling back to browser mode.")
            webbrowser.open(url)
            while thread.is_alive():
                time.sleep(0.5)
            return 0

        try:
            api = WindowApi()
            window = webview.create_window(
                title="Mnemos",
                url=f"{url}?widget=1",
                width=config.window_width,
                height=config.window_height,
                frameless=config.frameless,
                transparent=config.transparent,
                on_top=config.on_top,
                background_color="#000000",
                easy_drag=False,
                js_api=api,
            )
            api.attach(window)
            tray = None
            try:
                from .tray import TrayController

                tray = TrayController(api, window, server.bundle.agent)
                tray.start()
            except Exception:
                logging.getLogger("mnemos.app").exception("System tray unavailable")
            try:
                webview.start(gui="qt", debug=args.debug)
            finally:
                if tray:
                    tray.stop()
                api.stop()
            return 0
        except Exception:
            logging.getLogger("mnemos.app").exception("Desktop window failed; using browser fallback")
            print(f"Desktop window unavailable. Opened {url} in the default browser.")
            webbrowser.open(url)
            while thread.is_alive():
                time.sleep(0.5)
            return 0
    except KeyboardInterrupt:
        return 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


if __name__ == "__main__":
    raise SystemExit(main())