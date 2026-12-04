from __future__ import annotations

import asyncio
import ctypes
import logging
import threading
from ctypes import wintypes
from typing import Callable

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as GSMTC,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)

from media_listener import _select_candidate_sessions

logger = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
VK_LEFT = 0x25
VK_RIGHT = 0x27

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEY_PLAY_PAUSE = 1
HOTKEY_NEXT = 2
HOTKEY_PREVIOUS = 3


async def _dispatch_smtc_action(source_filter: str, action_name: str) -> bool:
    manager = await GSMTC.request_async()
    candidates = _select_candidate_sessions(manager, source_filter)
    if not candidates:
        return False

    # Prefer an actively playing matching session first, else fall back to the top candidate.
    target = candidates[0]
    for session in candidates:
        try:
            pb = session.get_playback_info()
            if pb and pb.playback_status == PlaybackStatus.PLAYING:
                target = session
                break
        except Exception:
            pass

    method = getattr(target, action_name)
    return bool(await method())


async def toggle_play_pause(source_filter: str = "youtube_music") -> bool:
    return await _dispatch_smtc_action(source_filter, "try_toggle_play_pause_async")


async def next_track(source_filter: str = "youtube_music") -> bool:
    return await _dispatch_smtc_action(source_filter, "try_skip_next_async")


async def previous_track(source_filter: str = "youtube_music") -> bool:
    return await _dispatch_smtc_action(source_filter, "try_skip_previous_async")


def _run_async_action(coro_factory: Callable[[], object], label: str) -> None:
    def _worker() -> None:
        try:
            asyncio.run(coro_factory())  # type: ignore[arg-type]
        except Exception as exc:
            logger.debug("SMTC %s failed: %s", label, exc)

    threading.Thread(target=_worker, name=f"SMTC-{label}", daemon=True).start()


def run_toggle_play_pause(source_filter: str = "youtube_music") -> None:
    _run_async_action(lambda: toggle_play_pause(source_filter), "play_pause")


def run_next_track(source_filter: str = "youtube_music") -> None:
    _run_async_action(lambda: next_track(source_filter), "next")


def run_previous_track(source_filter: str = "youtube_music") -> None:
    _run_async_action(lambda: previous_track(source_filter), "previous")


class GlobalHotkeyListener:
    """Anti-cheat-safe global gaming hotkeys via Win32 RegisterHotKey."""

    def __init__(
        self,
        on_play_pause: Callable[[], None],
        on_next: Callable[[], None],
        on_previous: Callable[[], None],
    ) -> None:
        self._on_play_pause = on_play_pause
        self._on_next = on_next
        self._on_previous = on_previous

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready_event = threading.Event()
        self._stop_requested = False

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_requested = False
            self._thread_id = None
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop, name="GlobalHotkeys", daemon=True
            )
            self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            if thread is None:
                return
            self._stop_requested = True
            self._ready_event.wait(timeout=1.0)
            tid = self._thread_id
            if tid:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)

        if thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            if self._thread is thread:
                self._thread = None
                self._thread_id = None

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
        bindings = (
            (HOTKEY_PLAY_PAUSE, mods, VK_SPACE, "Ctrl+Alt+Space"),
            (HOTKEY_NEXT, mods, VK_RIGHT, "Ctrl+Alt+Right"),
            (HOTKEY_PREVIOUS, mods, VK_LEFT, "Ctrl+Alt+Left"),
        )
        registered: list[int] = []

        for hk_id, hk_mods, vk, label in bindings:
            if user32.RegisterHotKey(None, hk_id, hk_mods, vk):
                registered.append(hk_id)
            else:
                logger.warning("Could not register global hotkey %s", label)

        self._ready_event.set()
        if self._stop_requested:
            for hk_id in registered:
                user32.UnregisterHotKey(None, hk_id)
            return

        msg = wintypes.MSG()
        try:
            while not self._stop_requested:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    try:
                        if hk_id == HOTKEY_PLAY_PAUSE:
                            self._on_play_pause()
                        elif hk_id == HOTKEY_NEXT:
                            self._on_next()
                        elif hk_id == HOTKEY_PREVIOUS:
                            self._on_previous()
                    except Exception:
                        logger.exception("Global hotkey callback failed")
        finally:
            for hk_id in registered:
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
