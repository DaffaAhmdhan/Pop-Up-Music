from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

from config import (
    AppConfig,
    is_autostart_enabled,
    save_config,
    set_autostart,
)
from media_listener import TrackInfo, get_current_track
from notifier import MusicNotifier

logger = logging.getLogger(__name__)


def create_tray_icon_image(enabled: bool = True) -> Image.Image:
    """Draws a crisp 64x64 rounded badge with equalizer bars."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg_color = (24, 24, 28, 255) if enabled else (48, 48, 54, 255)
    accent = (255, 59, 92, 255) if enabled else (140, 140, 150, 255)
    highlight = (255, 255, 255, 230) if enabled else (190, 190, 200, 200)

    draw.rounded_rectangle((2, 2, size - 3, size - 3), radius=14, fill=bg_color)

    # Three equalizer bars + play-style accent dot
    bars = [
        (16, 28, 23, 48, accent),
        (28, 16, 36, 48, highlight),
        (41, 23, 48, 48, accent),
    ]
    for x0, y0, x1, y1, color in bars:
        draw.rounded_rectangle((x0, y0, x1, y1), radius=3, fill=color)

    return img


def save_app_ico(path: Path) -> Path:
    """Renders a 256x256 badge with vinyl accent ring and equalizer bars into a multi-size .ico."""
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle(
        (8, 8, size - 9, size - 9),
        radius=56,
        fill=(20, 21, 26, 255),
        outline=(52, 56, 70, 255),
        width=4,
    )
    # Vinyl accent ring
    draw.arc((32, 32, size - 33, size - 33), start=-50, end=120, fill=(255, 59, 92, 220), width=10)
    draw.arc((32, 32, size - 33, size - 33), start=140, end=290, fill=(99, 102, 241, 200), width=8)

    bars = [
        (74, 118, 98, 184, (255, 59, 92, 255)),
        (116, 72, 140, 184, (249, 250, 251, 255)),
        (158, 98, 182, 184, (255, 59, 92, 255)),
    ]
    for x0, y0, x1, y1, color in bars:
        draw.rounded_rectangle((x0, y0, x1, y1), radius=12, fill=color)

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return path


class TrayApp:
    """System tray controller for PopUp Music."""

    def __init__(
        self,
        config: AppConfig,
        notifier: MusicNotifier,
        on_refresh_requested: Callable[[], None],
        on_reset_dedup: Callable[[], None],
        on_quit_requested: Callable[[], None],
        on_open_player: Callable[[], None] | None = None,
        on_open_settings: Callable[[], None] | None = None,
        on_play_pause: Callable[[], None] | None = None,
        on_next_track: Callable[[], None] | None = None,
        on_previous_track: Callable[[], None] | None = None,
        on_hotkeys_toggled: Callable[[bool], None] | None = None,
    ) -> None:
        self._config = config
        self._notifier = notifier
        self._on_refresh_requested = on_refresh_requested
        self._on_reset_dedup = on_reset_dedup
        self._on_quit_requested = on_quit_requested
        self._on_open_player = on_open_player
        self._on_open_settings = on_open_settings
        self._on_play_pause = on_play_pause
        self._on_next_track = on_next_track
        self._on_previous_track = on_previous_track
        self._on_hotkeys_toggled = on_hotkeys_toggled

        self._lock = threading.Lock()
        self._current_track: TrackInfo | None = None
        self._icon: pystray.Icon | None = None

    def set_current_track(self, track: TrackInfo | None) -> None:
        with self._lock:
            self._current_track = track
        if self._icon is not None:
            try:
                self._icon.title = self._build_tooltip(track)
                self._icon.update_menu()
            except Exception as exc:
                logger.debug("Tray update error: %s", exc)

    def sync_from_config(self) -> None:
        if self._icon is None:
            return
        with self._lock:
            track = self._current_track
        try:
            self._icon.icon = create_tray_icon_image(enabled=self._config.enabled)
            self._icon.title = self._build_tooltip(track)
            self._icon.update_menu()
        except Exception as exc:
            logger.debug("Tray sync_from_config error: %s", exc)

    def _build_tooltip(self, track: TrackInfo | None) -> str:
        if not self._config.enabled:
            return "PopUp Music (Paused)"
        if track is not None:
            artist = track.artist or "Unknown Artist"
            text = f"PopUp Music — {track.title} ({artist})"
            return text[:120]
        return "PopUp Music — Idle"

    def _status_label(self, _item) -> str:
        with self._lock:
            track = self._current_track
        if track is None:
            return "Status: Idle"
        title = track.title if len(track.title) <= 36 else track.title[:33] + "..."
        return f"Playing: {title}"

    def _toggle_enabled(self, icon: pystray.Icon, _item) -> None:
        self._config.enabled = not self._config.enabled
        save_config(self._config)
        if self._config.enabled:
            self._on_reset_dedup()
            self._on_refresh_requested()
        icon.icon = create_tray_icon_image(enabled=self._config.enabled)
        icon.title = self._build_tooltip(self._current_track)
        icon.update_menu()

    def _set_source_filter(self, mode: str):
        def _handler(icon: pystray.Icon, _item) -> None:
            if self._config.source_filter == mode:
                return
            self._config.source_filter = mode
            save_config(self._config)
            self._on_reset_dedup()
            self._on_refresh_requested()
            icon.update_menu()

        return _handler

    def _set_notification_mode(self, mode: str):
        def _handler(icon: pystray.Icon, _item) -> None:
            if self._config.notification_mode == mode:
                return
            self._config.notification_mode = mode
            save_config(self._config)
            icon.update_menu()

        return _handler

    def _set_overlay_position(self, position: str):
        def _handler(icon: pystray.Icon, _item) -> None:
            if self._config.overlay_position == position:
                return
            self._config.overlay_position = position
            save_config(self._config)
            icon.update_menu()

        return _handler

    def _set_overlay_theme(self, theme: str):
        def _handler(icon: pystray.Icon, _item) -> None:
            if self._config.overlay_theme == theme:
                return
            self._config.overlay_theme = theme
            save_config(self._config)
            icon.update_menu()

        return _handler

    def _toggle_spin_cover(self, icon: pystray.Icon, _item) -> None:
        self._config.spin_cover = not self._config.spin_cover
        save_config(self._config)
        icon.update_menu()

    def _toggle_show_beats(self, icon: pystray.Icon, _item) -> None:
        self._config.show_beats = not self._config.show_beats
        save_config(self._config)
        icon.update_menu()

    def _toggle_hotkeys(self, icon: pystray.Icon, _item) -> None:
        self._config.global_hotkeys = not self._config.global_hotkeys
        save_config(self._config)
        if self._on_hotkeys_toggled is not None:
            self._on_hotkeys_toggled(self._config.global_hotkeys)
        icon.update_menu()

    def _open_player(self, _icon: pystray.Icon, _item) -> None:
        if self._on_open_player is not None:
            self._on_open_player()

    def _open_settings(self, _icon: pystray.Icon, _item) -> None:
        if self._on_open_settings is not None:
            self._on_open_settings()

    def _play_pause(self, _icon: pystray.Icon, _item) -> None:
        if self._on_play_pause is not None:
            self._on_play_pause()

    def _next_track(self, _icon: pystray.Icon, _item) -> None:
        if self._on_next_track is not None:
            self._on_next_track()

    def _previous_track(self, _icon: pystray.Icon, _item) -> None:
        if self._on_previous_track is not None:
            self._on_previous_track()

    def _show_now_playing(self, _icon: pystray.Icon, _item) -> None:
        def _worker() -> None:
            try:
                track = asyncio.run(get_current_track(self._config.source_filter))
                if track is not None:
                    self._notifier.show_track(
                        track,
                        silent=self._config.silent,
                        mode=self._config.notification_mode,
                        position=self._config.overlay_position,
                        duration_ms=self._config.overlay_duration_ms,
                        theme=self._config.overlay_theme,
                        spin_cover=self._config.spin_cover,
                        opacity=self._config.overlay_opacity,
                        scale=self._config.overlay_scale,
                        margin_x=self._config.overlay_margin_x,
                        margin_y=self._config.overlay_margin_y,
                        show_beats=self._config.show_beats,
                        layout=self._config.overlay_layout,
                        slide_animation=self._config.slide_animation,
                    )
                else:
                    self._notifier.show_status(
                        "PopUp Music",
                        "No matching music is currently playing.",
                        silent=self._config.silent,
                        mode=self._config.notification_mode,
                        position=self._config.overlay_position,
                        duration_ms=3000,
                        theme=self._config.overlay_theme,
                        opacity=self._config.overlay_opacity,
                        scale=self._config.overlay_scale,
                        margin_x=self._config.overlay_margin_x,
                        margin_y=self._config.overlay_margin_y,
                        show_beats=False,
                        layout=self._config.overlay_layout,
                        slide_animation=self._config.slide_animation,
                    )
            except Exception as exc:
                logger.exception("Show Now Playing failed: %s", exc)

        threading.Thread(target=_worker, daemon=True).start()

    def _toggle_autostart(self, icon: pystray.Icon, _item) -> None:
        try:
            target = not is_autostart_enabled()
            set_autostart(target)
        except Exception as exc:
            logger.exception("Failed to toggle autostart: %s", exc)
        icon.update_menu()

    def _quit(self, icon: pystray.Icon, _item) -> None:
        self._on_quit_requested()
        icon.stop()

    def _build_menu(self) -> pystray.Menu:
        source_menu = pystray.Menu(
            pystray.MenuItem(
                "YouTube Music & Browsers",
                self._set_source_filter("youtube_music"),
                checked=lambda _item: self._config.source_filter == "youtube_music",
                radio=True,
            ),
            pystray.MenuItem(
                "YouTube Music PWA / App Only",
                self._set_source_filter("pwa_only"),
                checked=lambda _item: self._config.source_filter == "pwa_only",
                radio=True,
            ),
            pystray.MenuItem(
                "All Media Players",
                self._set_source_filter("all"),
                checked=lambda _item: self._config.source_filter == "all",
                radio=True,
            ),
        )

        style_menu = pystray.Menu(
            pystray.MenuItem(
                "Fullscreen Overlay (Gaming)",
                self._set_notification_mode("overlay"),
                checked=lambda _item: self._config.notification_mode == "overlay",
                radio=True,
            ),
            pystray.MenuItem(
                "Auto (Overlay in Fullscreen)",
                self._set_notification_mode("auto"),
                checked=lambda _item: self._config.notification_mode == "auto",
                radio=True,
            ),
            pystray.MenuItem(
                "Native Windows Toast",
                self._set_notification_mode("toast"),
                checked=lambda _item: self._config.notification_mode == "toast",
                radio=True,
            ),
        )

        position_menu = pystray.Menu(
            pystray.MenuItem(
                "Bottom Right",
                self._set_overlay_position("bottom_right"),
                checked=lambda _item: self._config.overlay_position == "bottom_right",
                radio=True,
            ),
            pystray.MenuItem(
                "Top Right",
                self._set_overlay_position("top_right"),
                checked=lambda _item: self._config.overlay_position == "top_right",
                radio=True,
            ),
            pystray.MenuItem(
                "Top Left",
                self._set_overlay_position("top_left"),
                checked=lambda _item: self._config.overlay_position == "top_left",
                radio=True,
            ),
            pystray.MenuItem(
                "Bottom Left",
                self._set_overlay_position("bottom_left"),
                checked=lambda _item: self._config.overlay_position == "bottom_left",
                radio=True,
            ),
        )

        theme_menu = pystray.Menu(
            pystray.MenuItem(
                "Adaptive Blend (Color + Screen)",
                self._set_overlay_theme("adaptive_blend"),
                checked=lambda _item: self._config.overlay_theme == "adaptive_blend",
                radio=True,
            ),
            pystray.MenuItem(
                "Album Color Only",
                self._set_overlay_theme("album_color"),
                checked=lambda _item: self._config.overlay_theme == "album_color",
                radio=True,
            ),
            pystray.MenuItem(
                "Classic Dark",
                self._set_overlay_theme("dark"),
                checked=lambda _item: self._config.overlay_theme == "dark",
                radio=True,
            ),
        )

        items: list[pystray.MenuItem] = [
            pystray.MenuItem(self._status_label, lambda _i, _m: None, enabled=False),
            pystray.Menu.SEPARATOR,
        ]
        if self._on_open_player is not None:
            items.append(
                pystray.MenuItem("Open Music Player", self._open_player, default=True)
            )
        if self._on_open_settings is not None:
            items.append(pystray.MenuItem("Settings...", self._open_settings))
        if self._on_play_pause is not None:
            items.append(pystray.MenuItem("Play / Pause", self._play_pause))
        if self._on_next_track is not None:
            items.append(pystray.MenuItem("Next Track", self._next_track))
        if self._on_previous_track is not None:
            items.append(pystray.MenuItem("Previous Track", self._previous_track))
        if any(
            (
                self._on_open_player,
                self._on_open_settings,
                self._on_play_pause,
                self._on_next_track,
                self._on_previous_track,
            )
        ):
            items.append(pystray.Menu.SEPARATOR)

        items.extend(
            [
                pystray.MenuItem(
                    "Notifications Enabled",
                    self._toggle_enabled,
                    checked=lambda _item: self._config.enabled,
                ),
                pystray.MenuItem("Notification Style", style_menu),
                pystray.MenuItem("Overlay Theme", theme_menu),
                pystray.MenuItem("Overlay Position", position_menu),
                pystray.MenuItem(
                    "Spinning Cover Wheel",
                    self._toggle_spin_cover,
                    checked=lambda _item: self._config.spin_cover,
                ),
                pystray.MenuItem(
                    "Beat Visualizer",
                    self._toggle_show_beats,
                    checked=lambda _item: self._config.show_beats,
                ),
                pystray.MenuItem(
                    "Global Hotkeys (Ctrl+Alt+Space/←/→)",
                    self._toggle_hotkeys,
                    checked=lambda _item: self._config.global_hotkeys,
                ),
                pystray.MenuItem("Source Filter", source_menu),
                pystray.MenuItem("Show Now Playing", self._show_now_playing),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Start with Windows",
                    self._toggle_autostart,
                    checked=lambda _item: is_autostart_enabled(),
                ),
                pystray.MenuItem("Quit", self._quit),
            ]
        )

        return pystray.Menu(*items)

    def _create_icon(self) -> pystray.Icon:
        return pystray.Icon(
            name="PopUpMusic",
            icon=create_tray_icon_image(enabled=self._config.enabled),
            title=self._build_tooltip(None),
            menu=self._build_menu(),
        )

    def run(self) -> None:
        self._icon = self._create_icon()
        self._icon.run()

    def run_detached(self) -> None:
        self._icon = self._create_icon()
        self._icon.run_detached()

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
