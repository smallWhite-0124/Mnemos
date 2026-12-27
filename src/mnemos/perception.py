from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import Config


@dataclass(slots=True)
class WorldSnapshot:
    idle_seconds: float = 0.0
    fullscreen: bool = False
    app_name: str | None = None
    app_label: str | None = None
    category: str = "unknown"
    sensitive: bool = False
    title: str | None = None

    def to_public(self) -> dict[str, Any]:
        return asdict(self)


CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("code", ("code.exe", "cursor.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "sublime_text.exe", "rider64.exe", "webstorm64.exe", "windowsterminal.exe", "wt.exe")),
    ("writing", ("winword.exe", "wps.exe", "typora.exe", "obsidian.exe", "notion.exe")),
    ("reading", ("acrobat.exe", "acrord32.exe", "sumatrapdf.exe", "foxitreader.exe", "foxitpdfreader.exe", "zotero.exe", "calibre.exe")),
    ("meeting", ("zoom.exe", "teams.exe", "ms-teams.exe", "webex.exe", "dingtalk.exe", "feishu.exe", "lark.exe", "wemeetapp.exe")),
    ("media", ("vlc.exe", "potplayermini64.exe", "spotify.exe", "foobar2000.exe", "musicbee.exe", "mpc-hc64.exe")),
    ("browser", ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe")),
    ("terminal", ("powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe", "wt.exe")),
    ("social", ("wechat.exe", "weixin.exe", "qq.exe", "tim.exe", "telegram.exe", "discord.exe", "whatsapp.exe")),
    ("short_video", ("douyin.exe", "bilibili.exe", "kuaishou.exe")),
    ("gaming", ("steam.exe", "epicgameslauncher.exe", "battle.net.exe", "wegame.exe", "riotclientservices.exe")),
    ("files", ("explorer.exe",)),
]

APP_LABELS = {
    "code.exe": "VS Code",
    "cursor.exe": "Cursor",
    "devenv.exe": "Visual Studio",
    "pycharm64.exe": "PyCharm",
    "idea64.exe": "IntelliJ IDEA",
    "sublime_text.exe": "Sublime Text",
    "rider64.exe": "Rider",
    "webstorm64.exe": "WebStorm",
    "windowsterminal.exe": "Windows Terminal",
    "wt.exe": "Windows Terminal",
    "winword.exe": "Word",
    "excel.exe": "Excel",
    "powerpnt.exe": "PowerPoint",
    "wps.exe": "WPS",
    "typora.exe": "Typora",
    "obsidian.exe": "Obsidian",
    "notion.exe": "Notion",
    "acrobat.exe": "Acrobat",
    "acrord32.exe": "Acrobat Reader",
    "sumatrapdf.exe": "SumatraPDF",
    "foxitreader.exe": "Foxit Reader",
    "foxitpdfreader.exe": "Foxit Reader",
    "zotero.exe": "Zotero",
    "calibre.exe": "Calibre",
    "zoom.exe": "Zoom",
    "teams.exe": "Teams",
    "ms-teams.exe": "Teams",
    "webex.exe": "Webex",
    "dingtalk.exe": "钉钉",
    "feishu.exe": "飞书",
    "lark.exe": "飞书",
    "wemeetapp.exe": "腾讯会议",
    "vlc.exe": "VLC",
    "potplayermini64.exe": "PotPlayer",
    "spotify.exe": "Spotify",
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "命令提示符",
    "douyin.exe": "抖音",
    "bilibili.exe": "哔哩哔哩",
    "kuaishou.exe": "快手",
    "wechat.exe": "微信",
    "weixin.exe": "微信",
    "qq.exe": "QQ",
    "tim.exe": "TIM",
    "telegram.exe": "Telegram",
    "discord.exe": "Discord",
    "steam.exe": "Steam",
    "epicgameslauncher.exe": "Epic Games",
    "explorer.exe": "文件资源管理器",
    "notepad.exe": "记事本",
}

SENSITIVE_APPS = (
    "keepass",
    "1password",
    "bitwarden",
    "lastpass",
    "authenticator",
    "bank",
    "银行",
    "密码",
)

TITLE_WHITELIST_EXT = (".tex", ".py", ".md", ".ipynb", ".docx", ".pdf", ".txt", ".csv", ".xlsx", ".pptx")


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _Rect(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _Rect),
        ("rcWork", _Rect),
        ("dwFlags", wintypes.DWORD),
    ]


class PerceptionService:
    """Local Windows context detector. Process names require user permission."""

    def __init__(self, config: Config):
        self.config = config
        self._user32 = ctypes.windll.user32 if os.name == "nt" else None
        self._kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None
        self._lock = threading.Lock()
        self._last_external = WorldSnapshot()
        self._self_paths: set[str] = set()
        for value in (os.getenv("MNEMOS_SELF_EXE", ""), sys.executable):
            if value:
                try:
                    self._self_paths.add(str(Path(value).resolve()).casefold())
                except OSError:
                    self._self_paths.add(str(value).casefold())
        if self._user32 and self._kernel32:
            self._user32.GetForegroundWindow.restype = wintypes.HWND
            self._user32.MonitorFromWindow.restype = wintypes.HMONITOR
            self._kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            self._kernel32.OpenProcess.restype = wintypes.HANDLE
            self._kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]

    def snapshot(self, *, read_app_name: bool = False, read_title: bool = False) -> WorldSnapshot:
        if os.name != "nt":
            return WorldSnapshot()
        idle = self._idle_seconds()
        hwnd = self._foreground_window()
        if not hwnd:
            return WorldSnapshot(idle_seconds=idle)
        class_name = self._window_class(hwnd)
        if class_name in {"Progman", "WorkerW", "Shell_TrayWnd"}:
            return WorldSnapshot(idle_seconds=idle)
        fullscreen = self._is_fullscreen(hwnd)
        if not read_app_name:
            return WorldSnapshot(idle_seconds=idle, fullscreen=fullscreen)
        app_path = self._process_path(hwnd)
        app_name = Path(app_path).name if app_path else None
        if self._is_self_process(app_path, app_name):
            return self._cached_external(idle_seconds=idle)
        sensitive = self._is_sensitive(app_name)
        if sensitive:
            snapshot = WorldSnapshot(
                idle_seconds=idle,
                fullscreen=fullscreen,
                app_name=None,
                app_label=None,
                category="sensitive",
                sensitive=True,
            )
            self._remember_external(snapshot)
            return snapshot
        category = self.classify(app_name)
        app_label = self.label(app_name)
        title = self._safe_title(hwnd) if read_title else None
        snapshot = WorldSnapshot(
            idle_seconds=idle,
            fullscreen=fullscreen,
            app_name=app_name,
            app_label=app_label,
            category=category,
            title=title,
        )
        self._remember_external(snapshot)
        return snapshot

    def _is_self_process(self, app_path: str | None, app_name: str | None = None) -> bool:
        """Do not mistake Mnemos' own transparent window for the user's app."""
        if not app_path:
            return False
        try:
            normalized = str(Path(app_path).resolve()).casefold()
        except OSError:
            normalized = str(app_path).casefold()
        with self._lock:
            if normalized in self._self_paths:
                return True
        name = str(app_name or Path(app_path).name).casefold()
        return name in {"mnemos.exe", "mnemos"}

    def _remember_external(self, snapshot: WorldSnapshot) -> None:
        with self._lock:
            self._last_external = snapshot

    def _cached_external(self, *, idle_seconds: float) -> WorldSnapshot:
        """Keep the last external context while the user interacts with Mnemos."""
        with self._lock:
            cached = WorldSnapshot(**asdict(self._last_external))
        cached.idle_seconds = idle_seconds
        return cached

    @staticmethod
    def label(app_name: str | None) -> str | None:
        if not app_name:
            return None
        lower = Path(app_name).name.lower()
        return APP_LABELS.get(lower)

    @staticmethod
    def classify(app_name: str | None) -> str:
        if not app_name:
            return "unknown"
        lower = Path(app_name).name.lower()
        for category, names in CATEGORY_RULES:
            if lower in names:
                return category
        return "unknown"

    def _is_sensitive(self, app_name: str | None) -> bool:
        if not app_name:
            return False
        haystack = app_name.lower()
        for pattern in list(SENSITIVE_APPS) + list(self.config.perception_blocklist):
            needle = str(pattern).lower().replace("*", "").strip()
            if needle and needle in haystack:
                return True
        return False
    def _idle_seconds(self) -> float:
        assert self._kernel32 and self._user32
        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(_LastInputInfo)
        if not self._user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        now = self._kernel32.GetTickCount64()
        elapsed_ms = max(0, int(now) - int(info.dwTime))
        return round(elapsed_ms / 1000.0, 2)

    def _foreground_window(self):
        assert self._user32
        return self._user32.GetForegroundWindow()

    def _window_class(self, hwnd) -> str:
        assert self._user32
        buffer = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value

    def _process_name(self, hwnd) -> str | None:
        path = self._process_path(hwnd)
        return Path(path).name if path else None

    def _process_path(self, hwnd) -> str | None:
        assert self._user32 and self._kernel32
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        handle = self._kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return None
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value
        finally:
            self._kernel32.CloseHandle(handle)

    def _is_fullscreen(self, hwnd) -> bool:
        assert self._user32
        if not self._user32.IsWindowVisible(hwnd):
            return False
        rect = _Rect()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        monitor = self._user32.MonitorFromWindow(hwnd, 2)
        if not monitor:
            return False
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if not self._user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        mon = info.rcMonitor
        width = mon.right - mon.left
        height = mon.bottom - mon.top
        win_width = rect.right - rect.left
        win_height = rect.bottom - rect.top
        return (
            win_width >= width - 2
            and win_height >= height - 2
            and rect.left <= mon.left + 2
            and rect.top <= mon.top + 2
        )

    def _safe_title(self, hwnd) -> str | None:
        assert self._user32
        buffer = ctypes.create_unicode_buffer(512)
        self._user32.GetWindowTextW(hwnd, buffer, len(buffer))
        title = buffer.value.strip()
        if not title:
            return None
        import re

        domain = re.search(r"(?:https?://)?([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", title)
        if domain:
            return domain.group(1).lower()
        for ext in TITLE_WHITELIST_EXT:
            match = re.search(rf"([^\\/:*?\"<>|]+\{re.escape(ext)})", title, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
