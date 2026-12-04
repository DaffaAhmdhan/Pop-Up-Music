from __future__ import annotations

import json
import math
import os
import sys
import winreg
from dataclasses import asdict, dataclass
from pathlib import Path

APP_NAME = "PopUpMusic"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALID_SOURCE_FILTERS = ("youtube_music", "pwa_only", "all")
VALID_NOTIFICATION_MODES = ("overlay", "auto", "toast")
VALID_OVERLAY_POSITIONS = ("bottom_right", "top_right", "top_left", "bottom_left")
VALID_OVERLAY_THEMES = ("adaptive_blend", "album_color", "dark")
VALID_OVERLAY_LAYOUTS = ("card", "compact", "expanded")


def get_app_data_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / "AppData" / "Roaming" / APP_NAME


CONFIG_PATH = get_app_data_dir() / "config.json"


@dataclass
class AppConfig:
    enabled: bool = True
    source_filter: str = "youtube_music"
    debounce_ms: int = 400
    silent: bool = True
    notification_mode: str = "overlay"
    overlay_position: str = "bottom_right"
    overlay_duration_ms: int = 4000
    overlay_theme: str = "adaptive_blend"
    spin_cover: bool = True
    global_hotkeys: bool = True
    overlay_opacity: float = 0.88
    overlay_scale: float = 1.0
    overlay_margin_x: int = 24
    overlay_margin_y: int = 56
    show_beats: bool = True
    overlay_layout: str = "card"
    slide_animation: bool = True

    def normalized(self) -> AppConfig:
        source_filter = (
            self.source_filter
            if self.source_filter in VALID_SOURCE_FILTERS
            else "youtube_music"
        )
        notification_mode = (
            self.notification_mode
            if self.notification_mode in VALID_NOTIFICATION_MODES
            else "overlay"
        )
        overlay_position = (
            self.overlay_position
            if self.overlay_position in VALID_OVERLAY_POSITIONS
            else "bottom_right"
        )
        overlay_theme = (
            self.overlay_theme
            if self.overlay_theme in VALID_OVERLAY_THEMES
            else "adaptive_blend"
        )
        overlay_layout = (
            self.overlay_layout
            if self.overlay_layout in VALID_OVERLAY_LAYOUTS
            else "card"
        )
        debounce_ms = max(0, int(self.debounce_ms))
        overlay_duration_ms = max(1000, int(self.overlay_duration_ms))
        try:
            opacity_val = float(self.overlay_opacity)
            if math.isnan(opacity_val) or math.isinf(opacity_val):
                opacity_val = 0.88
        except (TypeError, ValueError):
            opacity_val = 0.88
        overlay_opacity = round(max(0.60, min(1.00, opacity_val)), 2)
        try:
            scale_val = float(self.overlay_scale)
            if math.isnan(scale_val) or math.isinf(scale_val):
                scale_val = 1.0
        except (TypeError, ValueError):
            scale_val = 1.0
        overlay_scale = round(max(0.80, min(1.40, scale_val)), 2)
        try:
            margin_x = max(0, min(300, int(self.overlay_margin_x)))
        except (TypeError, ValueError):
            margin_x = 24
        try:
            margin_y = max(0, min(300, int(self.overlay_margin_y)))
        except (TypeError, ValueError):
            margin_y = 56
        return AppConfig(
            enabled=bool(self.enabled),
            source_filter=source_filter,
            debounce_ms=debounce_ms,
            silent=bool(self.silent),
            notification_mode=notification_mode,
            overlay_position=overlay_position,
            overlay_duration_ms=overlay_duration_ms,
            overlay_theme=overlay_theme,
            spin_cover=bool(self.spin_cover),
            global_hotkeys=bool(self.global_hotkeys),
            overlay_opacity=overlay_opacity,
            overlay_scale=overlay_scale,
            overlay_margin_x=margin_x,
            overlay_margin_y=margin_y,
            show_beats=bool(self.show_beats),
            overlay_layout=overlay_layout,
            slide_animation=bool(self.slide_animation),
        )


def load_config(path: Path | None = None) -> AppConfig:
    target = path or CONFIG_PATH
    if not target.exists():
        return AppConfig()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
        cfg = AppConfig(
            enabled=raw.get("enabled", True),
            source_filter=raw.get("source_filter", "youtube_music"),
            debounce_ms=raw.get("debounce_ms", 400),
            silent=raw.get("silent", True),
            notification_mode=raw.get("notification_mode", "overlay"),
            overlay_position=raw.get("overlay_position", "bottom_right"),
            overlay_duration_ms=raw.get("overlay_duration_ms", 4000),
            overlay_theme=raw.get("overlay_theme", "adaptive_blend"),
            spin_cover=raw.get("spin_cover", True),
            global_hotkeys=raw.get("global_hotkeys", True),
            overlay_opacity=raw.get("overlay_opacity", 0.88),
            overlay_scale=raw.get("overlay_scale", 1.0),
            overlay_margin_x=raw.get("overlay_margin_x", 24),
            overlay_margin_y=raw.get("overlay_margin_y", 56),
            show_beats=raw.get("show_beats", True),
            overlay_layout=raw.get("overlay_layout", "card"),
            slide_animation=raw.get("slide_animation", True),
        )
        return cfg.normalized()
    except (OSError, ValueError, TypeError):
        return AppConfig()


def save_config(cfg: AppConfig, path: Path | None = None) -> None:
    target = path or CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = cfg.normalized()
    target.write_text(
        json.dumps(asdict(normalized), indent=2),
        encoding="utf-8",
    )


def get_pythonw_executable() -> Path:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        return pythonw
    venv_pythonw = Path(__file__).resolve().parent / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.exists():
        return venv_pythonw
    return exe


def build_autostart_command(main_script: Path | None = None) -> str:
    script = (main_script or (Path(__file__).resolve().parent / "main.py")).resolve()
    pythonw = get_pythonw_executable().resolve()
    return f'"{pythonw}" "{script}" --start-hidden'


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ
        ) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(value)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart(enabled: bool, main_script: Path | None = None) -> None:
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            cmd = build_autostart_command(main_script)
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
