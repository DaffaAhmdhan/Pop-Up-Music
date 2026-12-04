from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from pathlib import Path
from typing import Callable

import webview
from webview.menu import Menu, MenuAction, MenuSeparator

from config import get_app_data_dir

logger = logging.getLogger(__name__)

YOUTUBE_MUSIC_URL = "https://music.youtube.com"
DEFAULT_ICON_PATH = Path(__file__).resolve().parent / "app_icon.ico"

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1

_ICON_HANDLES: dict[tuple[str, int], int] = {}


def _load_hicon(icon_path: Path, size: int) -> int:
    key = (str(icon_path), size)
    cached = _ICON_HANDLES.get(key)
    if cached:
        return cached

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    handle = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
    if handle:
        _ICON_HANDLES[key] = int(handle)
        return int(handle)
    return 0


def _collect_non_tk_hwnds() -> list[int]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pid = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcessId()
    hwnds: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if "Tk" not in cls.value:
                hwnds.append(int(hwnd))
        return True

    user32.EnumWindows(_enum_cb, 0)
    return hwnds


def apply_window_icon(window, icon_path: Path | None = None) -> bool:
    """Applies app_icon.ico to a pywebview window's WinForms Form and Win32 HICON."""
    target_icon = (icon_path or DEFAULT_ICON_PATH).resolve()
    if not target_icon.is_file() or window is None:
        return False

    hwnd = 0
    native = getattr(window, "native", None)
    if native is not None:
        try:
            if not getattr(native, "InvokeRequired", False):
                from System.Drawing import Icon

                native.Icon = Icon(str(target_icon))
        except Exception as exc:
            logger.debug("Could not assign WinForms native.Icon: %s", exc)
        try:
            handle_obj = getattr(native, "Handle", None)
            if handle_obj is not None:
                hwnd = int(handle_obj.ToInt64())
        except Exception:
            hwnd = 0

    hicon_big = _load_hicon(target_icon, 32)
    hicon_small = _load_hicon(target_icon, 16)
    if not hicon_big and not hicon_small:
        return False

    targets = [hwnd] if hwnd else _collect_non_tk_hwnds()
    if not targets:
        return False

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendMessageW.restype = ctypes.c_ssize_t

    applied = False
    for target_hwnd in targets:
        if hicon_big:
            user32.SendMessageW(target_hwnd, WM_SETICON, ICON_BIG, hicon_big)
            applied = True
        if hicon_small:
            user32.SendMessageW(target_hwnd, WM_SETICON, ICON_SMALL, hicon_small)
            applied = True
    return applied


class MusicPlayerWindow:
    """Embedded Edge WebView2 YouTube Music window that hides to tray on close."""

    def __init__(
        self,
        start_hidden: bool = False,
        on_open_settings: Callable[[], None] | None = None,
        on_preview: Callable[[], None] | None = None,
        on_play_pause: Callable[[], None] | None = None,
        on_next_track: Callable[[], None] | None = None,
        on_previous_track: Callable[[], None] | None = None,
    ) -> None:
        self._allow_close = False
        self._storage_dir = get_app_data_dir() / "webview_profile"
        self._storage_dir.mkdir(parents=True, exist_ok=True)

        menu_items = self._build_menu(
            on_open_settings=on_open_settings,
            on_preview=on_preview,
            on_play_pause=on_play_pause,
            on_next_track=on_next_track,
            on_previous_track=on_previous_track,
        )

        self._window = webview.create_window(
            title="PopUp Music",
            url=YOUTUBE_MUSIC_URL,
            width=1180,
            height=760,
            min_size=(820, 560),
            hidden=start_hidden,
            background_color="#0F0F12",
            menu=menu_items,
        )
        if self._window is not None:
            self._window.events.closing += self._on_closing
            self._window.events.shown += lambda: apply_window_icon(self._window)

    def _build_menu(
        self,
        on_open_settings: Callable[[], None] | None,
        on_preview: Callable[[], None] | None,
        on_play_pause: Callable[[], None] | None,
        on_next_track: Callable[[], None] | None,
        on_previous_track: Callable[[], None] | None,
    ) -> list[Menu]:
        settings_items: list[Menu | MenuAction | MenuSeparator] = []
        if on_open_settings is not None:
            settings_items.append(MenuAction("Notification Settings...", on_open_settings))
        if on_preview is not None:
            settings_items.append(MenuAction("Preview Notification", on_preview))
        if settings_items:
            settings_items.append(MenuSeparator())
        settings_items.append(MenuAction("Hide to Tray", self.hide))

        menus: list[Menu] = [Menu("Settings", settings_items)]

        playback_items: list[Menu | MenuAction | MenuSeparator] = []
        if on_play_pause is not None:
            playback_items.append(MenuAction("Play / Pause", on_play_pause))
        if on_next_track is not None:
            playback_items.append(MenuAction("Next Track", on_next_track))
        if on_previous_track is not None:
            playback_items.append(MenuAction("Previous Track", on_previous_track))
        if playback_items:
            menus.append(Menu("Playback", playback_items))

        return menus

    def _on_closing(self) -> bool:
        if self._allow_close:
            return True
        self.hide()
        return False

    def show(self) -> None:
        if self._window is None:
            return
        try:
            self._window.show()
            self._window.restore()
            apply_window_icon(self._window)
        except Exception as exc:
            logger.debug("Could not show player window: %s", exc)

    def hide(self) -> None:
        if self._window is None:
            return
        try:
            self._window.hide()
        except Exception as exc:
            logger.debug("Could not hide player window: %s", exc)

    def close_permanently(self) -> None:
        self._allow_close = True
        if self._window is None:
            return
        try:
            self._window.destroy()
        except Exception as exc:
            logger.debug("Could not destroy player window: %s", exc)

    def run(self, on_ready: Callable[[], None] | None = None) -> None:
        icon_path = Path(__file__).resolve().parent / "app_icon.ico"
        webview.start(
            func=on_ready,
            gui="edgechromium",
            private_mode=False,
            storage_path=str(self._storage_dir),
            icon=str(icon_path) if icon_path.is_file() else None,
        )
