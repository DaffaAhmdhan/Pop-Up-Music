from __future__ import annotations

import argparse
import asyncio
import ctypes
import io
import logging
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from PIL import Image, ImageDraw

from config import get_app_data_dir, load_config
from media_controls import (
    GlobalHotkeyListener,
    run_next_track,
    run_previous_track,
    run_toggle_play_pause,
)
from media_listener import MediaListener, TrackInfo, list_active_sessions, save_cover_image
from notifier import MusicNotifier
from player_window import MusicPlayerWindow, apply_window_icon
from settings_window import SettingsAPI, SettingsWindow
from tray import TrayApp

ERROR_ALREADY_EXISTS = 183
MUTEX_NAMES = ("Global\\PopUpMusicAppMutex", "Local\\PopUpMusicAppMutex")
SIGNAL_EVENT_NAME = "Local\\PopUpMusicShowEvent"
SETTINGS_SIGNAL_EVENT_NAME = "Local\\PopUpMusicSettingsEvent"
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0


def setup_logging(verbose: bool = False) -> None:
    log_dir = get_app_data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    level = logging.DEBUG if verbose else logging.INFO
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=512 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    handlers: list[logging.Handler] = [file_handler]
    if sys.stdout is not None and hasattr(sys.stdout, "write"):
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        handlers.append(stream_handler)

    logging.basicConfig(level=level, handlers=handlers, force=True)


def acquire_single_instance_mutex():
    """Returns a mutex handle, or None if another instance is already running."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p

    for name in MUTEX_NAMES:
        handle = kernel32.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if handle:
            if err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return None
            return handle
    return True


def release_mutex(handle) -> None:
    if isinstance(handle, int) and handle > 0:
        ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)


def set_windows_app_id(app_id: str = "Daffa.PopUpMusic.App") -> None:
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.HRESULT
        shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception as exc:
        logging.getLogger(__name__).debug("SetCurrentProcessExplicitAppUserModelID failed: %s", exc)


def create_named_event(name: str):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_wchar_p,
    ]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    return kernel32.CreateEventW(None, False, False, name)


def signal_named_event(name: str) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, name)
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def _create_sample_track() -> TrackInfo:
    img = Image.new("RGB", (128, 128), (34, 24, 48))
    draw = ImageDraw.Draw(img)
    draw.pieslice((16, 16, 112, 112), start=0, end=140, fill=(255, 59, 92))
    draw.pieslice((16, 16, 112, 112), start=180, end=310, fill=(99, 102, 241))
    draw.ellipse((46, 46, 82, 82), fill=(20, 21, 25))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    cover_path, cover_hash = save_cover_image(buf.getvalue())

    return TrackInfo(
        title="Midnight City — Special Extended Mix (Live Preview)",
        artist="YouTube Music Gaming Overlay",
        album="Hurry Up, We're Dreaming",
        source_app="PopUpMusic",
        cover_path=cover_path,
        cover_hash=cover_hash,
        position_s=84.0,
        duration_s=243.0,
    )


def run_list_sessions() -> int:
    sessions = asyncio.run(list_active_sessions())
    if not sessions:
        print("No active Windows SMTC media sessions found.")
        return 0

    print(f"Found {len(sessions)} SMTC session(s):")
    for idx, sess in enumerate(sessions, start=1):
        current_tag = " [CURRENT]" if sess["is_current"] == "True" else ""
        print(f"{idx}. App ID : {sess['source_app_user_model_id']}{current_tag}")
        print(f"   Status : {sess['status']}")
        print(f"   Title  : {sess['title'] or '(empty)'}")
        print(f"   Artist : {sess['artist'] or '(empty)'}")
    return 0


def run_test_toast() -> int:
    cfg = load_config()
    set_windows_app_id()
    notifier = MusicNotifier()
    sample = TrackInfo(
        title="Test Song — Now Playing",
        artist="YouTube Music Notifier",
        album="Test Album",
        source_app="PopUpMusic",
        cover_path=None,
        cover_hash=None,
    )
    notifier.show_track(sample, silent=cfg.silent, mode="toast")
    print("Test toast dispatched.")
    return 0


def run_test_overlay() -> int:
    cfg = load_config()
    set_windows_app_id()
    notifier = MusicNotifier()
    sample = _create_sample_track()
    try:
        notifier.show_track(
            sample,
            silent=cfg.silent,
            mode="overlay",
            position=cfg.overlay_position,
            duration_ms=2500,
            theme=cfg.overlay_theme,
            spin_cover=cfg.spin_cover,
            opacity=cfg.overlay_opacity,
            scale=cfg.overlay_scale,
            margin_x=cfg.overlay_margin_x,
            margin_y=cfg.overlay_margin_y,
            show_beats=cfg.show_beats,
            layout=cfg.overlay_layout,
            slide_animation=cfg.slide_animation,
        )
        time.sleep(3.2)
    finally:
        notifier.close()
    print("Test overlay displayed.")
    return 0


def _show_duplicate_instance_notice(cfg) -> None:
    set_windows_app_id()
    notifier = MusicNotifier()
    try:
        notifier.show_status(
            "PopUp Music",
            "Already running in background",
            silent=cfg.silent,
            mode=cfg.notification_mode,
            position=cfg.overlay_position,
            duration_ms=2200,
            theme=cfg.overlay_theme,
            spin_cover=False,
            opacity=cfg.overlay_opacity,
            scale=cfg.overlay_scale,
            margin_x=cfg.overlay_margin_x,
            margin_y=cfg.overlay_margin_y,
            show_beats=False,
            layout=cfg.overlay_layout,
            slide_animation=cfg.slide_animation,
        )
        if cfg.notification_mode in ("overlay", "auto"):
            time.sleep(2.7)
    finally:
        notifier.close()


def run_tray_app(
    notify_ready: bool = False,
    start_hidden: bool = False,
    open_settings: bool = False,
) -> int:
    mutex = acquire_single_instance_mutex()
    cfg = load_config()
    if mutex is None:
        logging.getLogger(__name__).info("Another instance of PopUpMusic is already running.")
        if open_settings:
            signal_named_event(SETTINGS_SIGNAL_EVENT_NAME)
        elif not start_hidden:
            if not signal_named_event(SIGNAL_EVENT_NAME) and notify_ready:
                _show_duplicate_instance_notice(cfg)
        elif notify_ready:
            _show_duplicate_instance_notice(cfg)
        return 0

    set_windows_app_id()
    notifier = MusicNotifier()
    logger = logging.getLogger(__name__)
    logger.info(
        "Starting PopUpMusic (mode=%s, filter=%s, enabled=%s, start_hidden=%s, open_settings=%s)",
        cfg.notification_mode,
        cfg.source_filter,
        cfg.enabled,
        start_hidden,
        open_settings,
    )

    show_event = create_named_event(SIGNAL_EVENT_NAME)
    settings_event = create_named_event(SETTINGS_SIGNAL_EVENT_NAME)
    stop_event = threading.Event()
    tray_holder: dict[str, TrayApp] = {}
    track_emitted = threading.Event()
    preview_track = _create_sample_track()

    def on_track_changed(track: TrackInfo) -> None:
        track_emitted.set()
        logger.info("Track changed: %s - %s [%s]", track.title, track.artist, track.source_app)
        notifier.show_track(
            track,
            silent=cfg.silent,
            mode=cfg.notification_mode,
            position=cfg.overlay_position,
            duration_ms=cfg.overlay_duration_ms,
            theme=cfg.overlay_theme,
            spin_cover=cfg.spin_cover,
            opacity=cfg.overlay_opacity,
            scale=cfg.overlay_scale,
            margin_x=cfg.overlay_margin_x,
            margin_y=cfg.overlay_margin_y,
            show_beats=cfg.show_beats,
            layout=cfg.overlay_layout,
            slide_animation=cfg.slide_animation,
        )

    def on_state_changed(track: TrackInfo | None) -> None:
        tray = tray_holder.get("tray")
        if tray is not None:
            tray.set_current_track(track)

    listener = MediaListener(
        get_source_filter=lambda: cfg.source_filter,
        get_debounce_ms=lambda: cfg.debounce_ms,
        is_enabled=lambda: cfg.enabled,
        on_track_changed=on_track_changed,
        on_state_changed=on_state_changed,
    )

    hotkeys = GlobalHotkeyListener(
        on_play_pause=lambda: run_toggle_play_pause(cfg.source_filter),
        on_next=lambda: run_next_track(cfg.source_filter),
        on_previous=lambda: run_previous_track(cfg.source_filter),
    )

    def on_hotkeys_toggled(enabled: bool) -> None:
        if enabled:
            hotkeys.start()
        else:
            hotkeys.stop()

    def on_source_filter_changed() -> None:
        listener.reset_deduplication()
        listener.trigger_refresh()

    def on_config_changed() -> None:
        tray = tray_holder.get("tray")
        if tray is not None:
            tray.sync_from_config()

    def on_preview() -> None:
        notifier.show_track(
            preview_track,
            silent=cfg.silent,
            mode=cfg.notification_mode,
            position=cfg.overlay_position,
            duration_ms=cfg.overlay_duration_ms,
            theme=cfg.overlay_theme,
            spin_cover=cfg.spin_cover,
            opacity=cfg.overlay_opacity,
            scale=cfg.overlay_scale,
            margin_x=cfg.overlay_margin_x,
            margin_y=cfg.overlay_margin_y,
            show_beats=cfg.show_beats,
            layout=cfg.overlay_layout,
            slide_animation=cfg.slide_animation,
        )

    settings_api = SettingsAPI(
        config=cfg,
        on_config_changed=on_config_changed,
        on_preview=on_preview,
        on_hotkeys_toggled=on_hotkeys_toggled,
        on_source_filter_changed=on_source_filter_changed,
    )
    settings_win = SettingsWindow(api=settings_api, start_visible=open_settings)

    player = MusicPlayerWindow(
        start_hidden=start_hidden or open_settings,
        on_open_settings=settings_win.show,
        on_preview=on_preview,
        on_play_pause=lambda: run_toggle_play_pause(cfg.source_filter),
        on_next_track=lambda: run_next_track(cfg.source_filter),
        on_previous_track=lambda: run_previous_track(cfg.source_filter),
    )

    def on_quit_requested() -> None:
        stop_event.set()
        listener.stop()
        hotkeys.stop()
        settings_win.close_permanently()
        player.close_permanently()

    tray = TrayApp(
        config=cfg,
        notifier=notifier,
        on_refresh_requested=listener.trigger_refresh,
        on_reset_dedup=listener.reset_deduplication,
        on_quit_requested=on_quit_requested,
        on_open_player=player.show,
        on_open_settings=settings_win.show,
        on_play_pause=lambda: run_toggle_play_pause(cfg.source_filter),
        on_next_track=lambda: run_next_track(cfg.source_filter),
        on_previous_track=lambda: run_previous_track(cfg.source_filter),
        on_hotkeys_toggled=on_hotkeys_toggled,
    )
    tray_holder["tray"] = tray

    def _listener_thread() -> None:
        try:
            asyncio.run(listener.run())
        except Exception:
            logger.exception("MediaListener thread crashed")

    def _signal_watcher_thread() -> None:
        handles = [h for h in (show_event, settings_event) if isinstance(h, int) and h > 0]
        if not handles:
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        arr_type = ctypes.c_void_p * len(handles)
        handle_arr = arr_type(*handles)
        while not stop_event.is_set():
            res = kernel32.WaitForMultipleObjects(len(handles), handle_arr, False, 500)
            if stop_event.is_set():
                break
            if res == WAIT_OBJECT_0 and show_event:
                player.show()
            elif (
                res == WAIT_OBJECT_0 + (1 if show_event else 0)
                and settings_event
            ):
                settings_win.show()

    bg_thread = threading.Thread(target=_listener_thread, name="SMTCListener", daemon=True)
    watcher_thread = threading.Thread(target=_signal_watcher_thread, name="SignalWatcher", daemon=True)

    def _on_webview_ready() -> None:
        apply_window_icon(player._window)
        apply_window_icon(settings_win._window)
        bg_thread.start()
        watcher_thread.start()
        if cfg.global_hotkeys:
            hotkeys.start()
        tray.run_detached()

        if notify_ready and start_hidden:
            def _ready_notice_worker() -> None:
                if not track_emitted.wait(timeout=1.0):
                    notifier.show_status(
                        "PopUp Music Ready",
                        "Listening for YouTube Music",
                        silent=cfg.silent,
                        mode=cfg.notification_mode,
                        position=cfg.overlay_position,
                        duration_ms=2500,
                        theme=cfg.overlay_theme,
                        spin_cover=False,
                        opacity=cfg.overlay_opacity,
                        scale=cfg.overlay_scale,
                        margin_x=cfg.overlay_margin_x,
                        margin_y=cfg.overlay_margin_y,
                        layout=cfg.overlay_layout,
                        slide_animation=cfg.slide_animation,
                    )

            threading.Thread(target=_ready_notice_worker, name="ReadyNotice", daemon=True).start()

    try:
        player.run(on_ready=_on_webview_ready)
    finally:
        stop_event.set()
        listener.stop()
        hotkeys.stop()
        settings_win.close_permanently()
        tray.stop()
        if bg_thread.is_alive():
            bg_thread.join(timeout=2.0)
        if watcher_thread.is_alive():
            watcher_thread.join(timeout=1.0)
        notifier.close()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        for h in (show_event, settings_event):
            if isinstance(h, int) and h > 0:
                kernel32.CloseHandle(h)
        release_mutex(mutex)
        logger.info("PopUpMusic exited cleanly.")

    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Windows background YouTube Music player and gaming overlay notifier."
    )
    parser.add_argument(
        "--list-sessions",
        action="store_true",
        help="List all active Windows SMTC media sessions and exit.",
    )
    parser.add_argument(
        "--test-toast",
        action="store_true",
        help="Show a sample silent Windows toast notification and exit.",
    )
    parser.add_argument(
        "--test-overlay",
        action="store_true",
        help="Show a sample fullscreen-safe overlay notification and exit.",
    )
    parser.add_argument(
        "--notify-ready",
        action="store_true",
        help="Show a startup confirmation notification (or already-running notice).",
    )
    parser.add_argument(
        "--start-hidden",
        action="store_true",
        help="Start directly in the system tray without opening the player window.",
    )
    parser.add_argument(
        "--settings",
        action="store_true",
        help="Open the Settings window.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging(verbose=args.verbose)

    if args.list_sessions:
        return run_list_sessions()
    if args.test_toast:
        return run_test_toast()
    if args.test_overlay:
        return run_test_overlay()
    return run_tray_app(
        notify_ready=args.notify_ready,
        start_hidden=args.start_hidden,
        open_settings=args.settings,
    )


if __name__ == "__main__":
    raise SystemExit(main())
