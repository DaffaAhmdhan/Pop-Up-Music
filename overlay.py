from __future__ import annotations

import colorsys
import ctypes
import functools
import logging
import queue
import threading
import time
import tkinter as tk
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageGrab

from audio_meter import AudioBeatMeter

logger = logging.getLogger(__name__)

CARD_BG = (20, 21, 25)
CARD_BORDER = (46, 48, 56)
ACCENT_COLOR = (255, 59, 92)
SECONDARY_ACCENT_COLOR = (99, 102, 241)
TITLE_COLOR = (249, 250, 251)
ARTIST_COLOR = (201, 205, 214)

LIGHT_SURFACE = (244, 246, 250)
DARK_SURFACE = (16, 17, 22)
LIGHT_TITLE_COLOR = (17, 19, 24)
LIGHT_ARTIST_COLOR = (58, 63, 75)

CARD_WIDTH = 360
CARD_HEIGHT = 88
COVER_SIZE = 64

LAYOUT_SPECS: dict[str, dict[str, int | bool]] = {
    "card": {
        "width": 360,
        "height": 88,
        "cover": 64,
        "radius": 16,
        "bars": 5,
        "show_eyebrow": True,
        "show_album": False,
    },
    "compact": {
        "width": 312,
        "height": 62,
        "cover": 44,
        "radius": 14,
        "bars": 4,
        "show_eyebrow": False,
        "show_album": False,
    },
    "expanded": {
        "width": 404,
        "height": 112,
        "cover": 78,
        "radius": 18,
        "bars": 5,
        "show_eyebrow": True,
        "show_album": True,
    },
}

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

MONITOR_DEFAULTTONEAREST = 2
IGNORED_FULLSCREEN_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Windows.UI.Core.CoreWindow",
}

RGB = tuple[int, int, int]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _LayeredWindowPresenter:
    """Renders 32-bit premultiplied BGRA images via Win32 UpdateLayeredWindow."""

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        self.user32.GetDC.argtypes = [wintypes.HWND]
        self.user32.GetDC.restype = wintypes.HDC
        self.user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self.user32.ReleaseDC.restype = ctypes.c_int
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        self.user32.SetWindowPos.restype = wintypes.BOOL
        self.user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND,
            wintypes.HDC,
            ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(_SIZE),
            wintypes.HDC,
            ctypes.POINTER(wintypes.POINT),
            wintypes.COLORREF,
            ctypes.POINTER(_BLENDFUNCTION),
            wintypes.DWORD,
        ]
        self.user32.UpdateLayeredWindow.restype = wintypes.BOOL

        self.gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self.gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self.gdi32.DeleteDC.argtypes = [wintypes.HDC]
        self.gdi32.DeleteDC.restype = wintypes.BOOL
        self.gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC,
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE,
            wintypes.DWORD,
        ]
        self.gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self.gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self.gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self.gdi32.DeleteObject.restype = wintypes.BOOL

        self._screen_dc = self.user32.GetDC(None)
        self._mem_dc = self.gdi32.CreateCompatibleDC(self._screen_dc)
        self._hbmp: wintypes.HBITMAP | None = None
        self._old_obj: wintypes.HGDIOBJ | None = None
        self._bits = ctypes.c_void_p()
        self._bmp_size = (0, 0)

    def _ensure_dib(self, width: int, height: int) -> None:
        if self._hbmp is not None and self._bmp_size == (width, height):
            return
        self._release_dib()
        bmi = _BITMAPINFOHEADER(
            biSize=ctypes.sizeof(_BITMAPINFOHEADER),
            biWidth=width,
            biHeight=-height,
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )
        hbmp = self.gdi32.CreateDIBSection(
            self._mem_dc,
            ctypes.byref(bmi),
            0,
            ctypes.byref(self._bits),
            None,
            0,
        )
        if not hbmp:
            raise OSError(f"CreateDIBSection failed: {ctypes.get_last_error()}")
        self._hbmp = hbmp
        self._old_obj = self.gdi32.SelectObject(self._mem_dc, hbmp)
        self._bmp_size = (width, height)

    def _release_dib(self) -> None:
        if self._old_obj is not None and self._mem_dc:
            self.gdi32.SelectObject(self._mem_dc, self._old_obj)
            self._old_obj = None
        if self._hbmp is not None:
            self.gdi32.DeleteObject(self._hbmp)
            self._hbmp = None
        self._bmp_size = (0, 0)

    def present(
        self,
        hwnd: int,
        image: Image.Image,
        x: int,
        y: int,
        alpha: float = 1.0,
        show: bool = False,
    ) -> None:
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        w, h = rgba.size
        self._ensure_dib(w, h)

        bgra_bytes = rgba.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(self._bits, bgra_bytes, len(bgra_bytes))

        const_alpha = max(0, min(255, round(alpha * 255)))
        pt_dst = wintypes.POINT(int(x), int(y))
        pt_src = wintypes.POINT(0, 0)
        sz = _SIZE(w, h)
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, const_alpha, AC_SRC_ALPHA)

        ok = self.user32.UpdateLayeredWindow(
            wintypes.HWND(hwnd),
            self._screen_dc,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            self._mem_dc,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )
        if not ok:
            logger.warning("UpdateLayeredWindow failed: %s", ctypes.get_last_error())
        if show:
            self.user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)
            self.assert_topmost(hwnd)

    def assert_topmost(self, hwnd: int) -> None:
        self.user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE,
        )

    def hide(self, hwnd: int) -> None:
        self.user32.ShowWindow(wintypes.HWND(hwnd), SW_HIDE)

    def close(self) -> None:
        self._release_dib()
        if self._mem_dc:
            self.gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            self.user32.ReleaseDC(None, self._screen_dc)
            self._screen_dc = None


def is_fullscreen_app_active() -> bool:
    """Returns True when the foreground window covers its entire monitor."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        if class_buf.value in IGNORED_FULLSCREEN_CLASSES:
            return False

        win_rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(win_rect)):
            return False

        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not monitor:
            return False

        mon_info = _MONITORINFO()
        mon_info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(mon_info)):
            return False

        mon_rect = mon_info.rcMonitor
        return (
            win_rect.left <= mon_rect.left
            and win_rect.top <= mon_rect.top
            and win_rect.right >= mon_rect.right
            and win_rect.bottom >= mon_rect.bottom
        )
    except Exception as exc:
        logger.debug("Fullscreen check failed: %s", exc)
        return False


def capture_screen_region(
    x: int,
    y: int,
    width: int,
    height: int,
) -> Image.Image | None:
    """Captures the desktop region behind the overlay card; returns None on failure."""
    try:
        grabbed = ImageGrab.grab(bbox=(x, y, x + width, y + height))
        rgb = grabbed.convert("RGB")
        if rgb.size != (width, height):
            rgb = rgb.resize((width, height), Image.Resampling.BILINEAR)
        return rgb
    except Exception as exc:
        logger.debug("Screen capture unavailable: %s", exc)
        return None


def interpolate_color(c1: RGB, c2: RGB, t: float) -> RGB:
    """Linearly interpolates two RGB colors with t clamped to [0.0, 1.0]."""
    clamped = max(0.0, min(1.0, float(t)))
    return (
        max(0, min(255, round(c1[0] + (c2[0] - c1[0]) * clamped))),
        max(0, min(255, round(c1[1] + (c2[1] - c1[1]) * clamped))),
        max(0, min(255, round(c1[2] + (c2[2] - c1[2]) * clamped))),
    )


def compute_marquee_offset(
    text_w: float,
    max_w: float,
    elapsed: float,
    pause_s: float = 1.0,
    speed_px_s: float = 34.0,
) -> float:
    """Computes horizontal marquee scroll offset for overflowing titles."""
    if text_w <= max_w or max_w <= 0:
        return 0.0
    travel = (text_w - max_w) + 12.0
    scroll_dur = travel / max(1.0, speed_px_s)
    cycle = pause_s + scroll_dur + pause_s + 0.5
    t = max(0.0, float(elapsed)) % cycle
    if t <= pause_s:
        return 0.0
    t_scroll = t - pause_s
    if t_scroll < scroll_dur:
        return t_scroll * speed_px_s
    if t_scroll <= scroll_dur + pause_s:
        return travel
    return 0.0


def _boost_vivid_color(rgb: RGB) -> RGB:
    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    s = max(s, 0.58)
    v = max(0.68, min(0.95, v))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return (round(r * 255), round(g * 255), round(b * 255))


def _shift_hue(rgb: RGB, hue_delta: float = 0.14) -> RGB:
    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    r, g, b = colorsys.hsv_to_rgb((h + hue_delta) % 1.0, max(s, 0.62), max(v, 0.72))
    return (round(r * 255), round(g * 255), round(b * 255))


def _extract_palette_from_image(img: Image.Image) -> tuple[RGB, RGB] | None:
    sample = img.convert("RGB").resize((48, 48), Image.Resampling.BILINEAR)
    num_bins = 12
    bin_weights = [0.0] * num_bins
    bin_rgb_sums = [[0.0, 0.0, 0.0] for _ in range(num_bins)]

    for r, g, b in sample.get_flattened_data():
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if v < 0.18 or v > 0.96 or s < 0.18:
            continue
        weight = (s**1.5) * (0.45 + 0.55 * v)
        idx = int(h * num_bins) % num_bins
        bin_weights[idx] += weight
        bin_rgb_sums[idx][0] += r * weight
        bin_rgb_sums[idx][1] += g * weight
        bin_rgb_sums[idx][2] += b * weight

    best_idx = max(range(num_bins), key=lambda i: bin_weights[i])
    if bin_weights[best_idx] <= 0.0:
        return None

    w1 = bin_weights[best_idx]
    primary = _boost_vivid_color(
        (
            round(bin_rgb_sums[best_idx][0] / w1),
            round(bin_rgb_sums[best_idx][1] / w1),
            round(bin_rgb_sums[best_idx][2] / w1),
        )
    )

    second_idx = -1
    second_weight = 0.0
    for i in range(num_bins):
        dist = min(abs(i - best_idx), num_bins - abs(i - best_idx))
        if dist >= 2 and bin_weights[i] > second_weight:
            second_idx = i
            second_weight = bin_weights[i]

    if second_idx != -1 and second_weight >= w1 * 0.18:
        secondary = _boost_vivid_color(
            (
                round(bin_rgb_sums[second_idx][0] / second_weight),
                round(bin_rgb_sums[second_idx][1] / second_weight),
                round(bin_rgb_sums[second_idx][2] / second_weight),
            )
        )
    else:
        secondary = _shift_hue(primary)

    return primary, secondary


def extract_track_palette(
    cover_path: str | None = None,
    backdrop: Image.Image | None = None,
) -> tuple[RGB, RGB]:
    """Extracts a vivid (primary, secondary) RGB palette from album cover or backdrop."""
    if cover_path and Path(cover_path).is_file():
        try:
            with Image.open(cover_path) as cover_img:
                palette = _extract_palette_from_image(cover_img)
                if palette is not None:
                    return palette
        except Exception as exc:
            logger.debug("Palette extraction failed for %s: %s", cover_path, exc)

    if backdrop is not None:
        palette = _extract_palette_from_image(backdrop)
        if palette is not None:
            return palette

    return ACCENT_COLOR, SECONDARY_ACCENT_COLOR


def _average_luminance(img: Image.Image) -> float:
    tiny = img.convert("RGB").resize((24, 12), Image.Resampling.BILINEAR)
    pixels = list(tiny.get_flattened_data())
    if not pixels:
        return 0.0
    total = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels)
    return total / len(pixels)


def _adapt_accent_for_surface(accent: RGB, is_light: bool) -> RGB:
    h, s, v = colorsys.rgb_to_hsv(accent[0] / 255.0, accent[1] / 255.0, accent[2] / 255.0)
    if is_light:
        r, g, b = colorsys.hsv_to_rgb(h, max(s, 0.68), min(v, 0.66))
    else:
        r, g, b = colorsys.hsv_to_rgb(h, max(s, 0.56), max(v, 0.80))
    return (round(r * 255), round(g * 255), round(b * 255))


def _load_font(filename: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = Path(r"C:\Windows\Fonts") / filename
    if font_path.is_file():
        try:
            return ImageFont.truetype(str(font_path), size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def _truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    clean = " ".join(text.split())
    if not clean:
        return ""
    if draw.textlength(clean, font=font) <= max_width:
        return clean
    ellipsis = "…"
    lo, hi = 0, len(clean)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = clean[:mid].rstrip() + ellipsis
        if draw.textlength(candidate, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return clean[:lo].rstrip() + ellipsis if lo > 0 else ellipsis


@functools.lru_cache(maxsize=8)
def _make_circle_mask(size: int) -> Image.Image:
    scale = 2
    hi_size = size * scale
    hi_mask = Image.new("L", (hi_size, hi_size), 0)
    ImageDraw.Draw(hi_mask).ellipse((0, 0, hi_size - 1, hi_size - 1), fill=255)
    return hi_mask.resize((size, size), Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=24)
def _make_rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    scale = 2
    hi_w, hi_h = width * scale, height * scale
    hi_mask = Image.new("L", (hi_w, hi_h), 0)
    ImageDraw.Draw(hi_mask).rounded_rectangle(
        (0, 0, hi_w - 1, hi_h - 1), radius=radius * scale, fill=255
    )
    return hi_mask.resize((width, height), Image.Resampling.LANCZOS)


def _load_cover_square(cover_path: str | None, size: int) -> Image.Image | None:
    if not cover_path or not Path(cover_path).is_file():
        return None
    try:
        with Image.open(cover_path) as raw_img:
            img = raw_img.convert("RGB")
            w, h = img.size
            crop_side = min(w, h)
            left = (w - crop_side) // 2
            top = (h - crop_side) // 2
            cropped = img.crop((left, top, left + crop_side, top + crop_side))
            return cropped.resize((size, size), Image.Resampling.LANCZOS)
    except Exception as exc:
        logger.debug("Failed to load overlay cover %s: %s", cover_path, exc)
        return None


def _build_fallback_disc(size: int, accent: RGB, is_light: bool) -> Image.Image:
    disc_bg = (212, 217, 228) if is_light else (26, 28, 36)
    groove_1 = (188, 194, 208) if is_light else (42, 46, 58)
    groove_2 = (172, 178, 194) if is_light else (56, 60, 76)
    disc = Image.new("RGB", (size, size), disc_bg)
    draw = ImageDraw.Draw(disc)
    p1 = max(4, round(6 * size / 64.0))
    p2 = max(8, round(13 * size / 64.0))
    p3 = max(6, round(9 * size / 64.0))
    p4 = max(10, round(16 * size / 64.0))
    draw.ellipse((p1, p1, size - p1 - 1, size - p1 - 1), outline=groove_1, width=1)
    draw.ellipse((p2, p2, size - p2 - 1, size - p2 - 1), outline=groove_2, width=1)
    draw.arc((p3, p3, size - p3 - 1, size - p3 - 1), start=-45, end=75, fill=accent, width=max(2, round(3 * size / 64.0)))
    draw.arc((p4, p4, size - p4 - 1, size - p4 - 1), start=135, end=230, fill=accent, width=max(2, round(2 * size / 64.0)))
    return disc


def _draw_fallback_cover(
    card: Image.Image,
    x: int,
    y: int,
    size: int,
    accent: RGB = ACCENT_COLOR,
    is_light: bool = False,
) -> None:
    badge_bg = (224, 228, 238) if is_light else (30, 32, 40)
    center_bar = LIGHT_TITLE_COLOR if is_light else TITLE_COLOR
    badge = Image.new("RGB", (size, size), badge_bg)
    draw = ImageDraw.Draw(badge)
    f = size / 64.0
    bars = [
        (round(14 * f), round(30 * f), round(21 * f), round(50 * f), accent),
        (round(28 * f), round(16 * f), round(36 * f), round(50 * f), center_bar),
        (round(43 * f), round(24 * f), round(50 * f), round(50 * f), accent),
    ]
    for bx0, by0, bx1, by1, color in bars:
        draw.rounded_rectangle((bx0, by0, bx1, by1), radius=max(2, round(3 * f)), fill=color)

    mask = _make_rounded_mask(size, size, max(6, round(10 * f)))
    card.paste(badge, (x, y), mask)


def _paste_cover_art(
    card: Image.Image,
    cover_path: str | None,
    x: int,
    y: int,
    size: int,
    accent: RGB = ACCENT_COLOR,
    is_light: bool = False,
    spin_cover: bool = True,
    cover_angle: float = 0.0,
    cover_image: Image.Image | None = None,
    spindle_color: RGB | None = None,
    beat_pulse: bool = False,
) -> None:
    square = cover_image
    if square is not None and square.size != (size, size):
        square = square.resize((size, size), Image.Resampling.LANCZOS)
    if square is None:
        square = _load_cover_square(cover_path, size)

    f = size / 64.0
    if spin_cover:
        disc = square if square is not None else _build_fallback_disc(size, accent, is_light)
        if cover_angle % 360.0 != 0.0:
            fill_rgb = (212, 217, 228) if is_light else (26, 28, 36)
            disc = disc.rotate(
                -(cover_angle % 360.0),
                resample=Image.Resampling.BICUBIC,
                expand=False,
                fillcolor=fill_rgb,
            )
        card.paste(disc, (x, y), _make_circle_mask(size))

        draw = ImageDraw.Draw(card)
        ring_color = interpolate_color((170, 176, 190) if is_light else (72, 76, 92), accent, 0.45)
        if beat_pulse:
            ring_color = interpolate_color(ring_color, accent, 0.65)
        draw.ellipse(
            (x, y, x + size - 1, y + size - 1),
            outline=ring_color + (255,),
            width=2 if beat_pulse else 1,
        )

        cx = x + size // 2
        cy = y + size // 2
        hub_r = max(4, round(6 * f))
        dot_r = max(2, round(3 * f))
        hub_fill = (24, 26, 32) if not is_light else (40, 44, 54)
        hub_ring = interpolate_color(hub_fill, accent, 0.55)
        dot_color = spindle_color or (LIGHT_SURFACE if is_light else DARK_SURFACE)
        draw.ellipse((cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r), fill=hub_fill + (255,), outline=hub_ring + (255,), width=1)
        draw.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill=dot_color + (255,))
        return

    if square is not None:
        mask = _make_rounded_mask(size, size, max(6, round(10 * f)))
        card.paste(square, (x, y), mask)
        return

    _draw_fallback_cover(card, x, y, size, accent=accent, is_light=is_light)


def _draw_beat_bars(
    draw: ImageDraw.ImageDraw,
    width: int,
    height: int,
    scale: float,
    levels: list[float],
    primary_color: RGB,
    secondary_color: RGB,
    is_light: bool,
    max_h_override: int | None = None,
) -> None:
    count = len(levels)
    if count == 0:
        return
    bar_w = max(3, round(4 * scale))
    gap = max(2, round(3 * scale))
    total_w = count * bar_w + (count - 1) * gap
    right_pad = max(14, round(16 * scale))
    start_x = width - right_pad - total_w
    center_y = height // 2
    max_h = max_h_override if max_h_override is not None else max(16, round(40 * scale))
    min_h = max(4, round(6 * scale))
    bar_radius = max(1, bar_w // 2)

    for idx, raw_lvl in enumerate(levels):
        lvl = max(0.0, min(1.0, float(raw_lvl)))
        bar_h = max(min_h, round(min_h + (max_h - min_h) * lvl))
        x0 = start_x + idx * (bar_w + gap)
        x1 = x0 + bar_w
        y0 = center_y - bar_h // 2
        y1 = y0 + bar_h

        t = idx / max(1, count - 1)
        col = interpolate_color(primary_color, secondary_color, t)
        if lvl > 0.72:
            highlight = primary_color if is_light else (255, 255, 255)
            col = interpolate_color(col, highlight, 0.25)

        draw.rounded_rectangle((x0, y0, x1, y1), radius=bar_radius, fill=col + (245,))


def _draw_marquee_title(
    card: Image.Image,
    x: int,
    y: int,
    max_w: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    color: RGB,
    elapsed: float,
) -> None:
    clean = " ".join(text.split()) or "Unknown Track"
    probe_draw = ImageDraw.Draw(card)
    text_w = probe_draw.textlength(clean, font=font)
    if text_w <= max_w:
        probe_draw.text((x, y), clean, font=font, fill=color + (255,))
        return

    offset = compute_marquee_offset(text_w, max_w, elapsed)
    bbox = probe_draw.textbbox((0, 0), clean, font=font)
    strip_h = max(20, (bbox[3] - bbox[1]) + 8)
    strip = Image.new("RGBA", (max_w, strip_h), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(strip)
    s_draw.text((-round(offset), 0), clean, font=font, fill=color + (255,))

    # Apply soft horizontal edge fade so clipped scrolling text never looks harsh.
    fade_px = min(10, max_w // 6)
    if fade_px > 1:
        alpha_band = strip.getchannel("A")
        px = alpha_band.load()
        for cx in range(max_w):
            factor = 1.0
            if offset > 0 and cx < fade_px:
                factor = cx / fade_px
            elif cx >= max_w - fade_px:
                factor = (max_w - 1 - cx) / fade_px
            if factor < 1.0:
                for cy in range(strip_h):
                    val = px[cx, cy]
                    if val:
                        px[cx, cy] = round(val * factor)
        strip.putalpha(alpha_band)

    card.alpha_composite(strip, (x, y))


def _build_card_surface(
    width: int,
    height: int,
    theme: str,
    backdrop: Image.Image | None,
    accent: RGB,
    blur_backdrop: bool,
) -> tuple[Image.Image, RGB, RGB, RGB, RGB, bool]:
    """Builds the card background and chooses foreground colors for crisp contrast."""
    if theme == "dark":
        surface = Image.new("RGBA", (width, height), CARD_BG + (244,))
        return surface, CARD_BORDER, ACCENT_COLOR, TITLE_COLOR, ARTIST_COLOR, False

    if theme == "album_color":
        tinted_left = interpolate_color(CARD_BG, accent, 0.22)
        tinted_right = interpolate_color(CARD_BG, accent, 0.08)
        surface = _horizontal_gradient_rgba(width, height, tinted_left, tinted_right, alpha=244)
        border = interpolate_color(CARD_BORDER, accent, 0.55)
        eyebrow = _adapt_accent_for_surface(accent, is_light=False)
        return surface, border, eyebrow, TITLE_COLOR, ARTIST_COLOR, False

    # Default: adaptive_blend
    if backdrop is not None:
        base = backdrop.convert("RGB")
        if base.size != (width, height):
            base = base.resize((width, height), Image.Resampling.BILINEAR)
        if blur_backdrop:
            base = base.filter(ImageFilter.GaussianBlur(radius=14))
        luminance = _average_luminance(base)
    else:
        base = Image.new("RGB", (width, height), CARD_BG)
        luminance = 21.0

    is_light = luminance > 145.0
    if is_light:
        glass = Image.new("RGB", (width, height), LIGHT_SURFACE)
        blended = Image.blend(base, glass, 0.55)
        wash = Image.new("RGB", (width, height), accent)
        blended = Image.blend(blended, wash, 0.10)
        rgba = blended.convert("RGBA")
        rgba.putalpha(242)
        eyebrow = _adapt_accent_for_surface(accent, is_light=True)
        border = interpolate_color((195, 200, 212), eyebrow, 0.45)
        return rgba, border, eyebrow, LIGHT_TITLE_COLOR, LIGHT_ARTIST_COLOR, True

    glass = Image.new("RGB", (width, height), DARK_SURFACE)
    blended = Image.blend(base, glass, 0.55)
    wash = Image.new("RGB", (width, height), accent)
    blended = Image.blend(blended, wash, 0.14)
    rgba = blended.convert("RGBA")
    rgba.putalpha(242)
    eyebrow = _adapt_accent_for_surface(accent, is_light=False)
    border = interpolate_color((52, 56, 68), eyebrow, 0.55)
    return rgba, border, eyebrow, TITLE_COLOR, ARTIST_COLOR, False


def _horizontal_gradient_rgba(
    width: int,
    height: int,
    left_rgb: RGB,
    right_rgb: RGB,
    alpha: int = 244,
) -> Image.Image:
    row = Image.new("RGBA", (width, 1))
    px = row.load()
    denom = max(1, width - 1)
    for x in range(width):
        col = interpolate_color(left_rgb, right_rgb, x / denom)
        px[x, 0] = col + (alpha,)
    return row.resize((width, height), Image.Resampling.NEAREST)


def _apply_shadow(card: Image.Image, radius: int, scale: float) -> Image.Image:
    pad = max(10, round(14 * scale))
    shadow_y = max(2, round(4 * scale))
    cw, ch = card.size
    canvas = Image.new("RGBA", (cw + 2 * pad, ch + 2 * pad), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (cw + 2 * pad, ch + 2 * pad), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow)
    s_draw.rounded_rectangle(
        (pad, pad + shadow_y, pad + cw - 1, pad + ch + shadow_y - 1),
        radius=radius,
        fill=(0, 0, 0, 115),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(4, round(8 * scale))))
    canvas.alpha_composite(shadow, (0, 0))
    canvas.alpha_composite(card, (pad, pad))
    return canvas


def get_layout_dimensions(layout: str, scale: float = 1.0) -> tuple[int, int, int]:
    spec = LAYOUT_SPECS.get(layout, LAYOUT_SPECS["card"])
    s = max(0.80, min(1.40, float(scale)))
    w = round(int(spec["width"]) * s)
    h = round(int(spec["height"]) * s)
    cover = max(28, (round(int(spec["cover"]) * s) // 2) * 2)
    return w, h, cover


def render_overlay_card(
    title: str,
    artist: str,
    cover_path: str | None = None,
    label: str = "NOW PLAYING",
    width: int = CARD_WIDTH,
    height: int = CARD_HEIGHT,
    theme: str = "adaptive_blend",
    backdrop: Image.Image | None = None,
    accent_color: RGB | None = None,
    blur_backdrop: bool = True,
    spin_cover: bool = True,
    cover_angle: float = 0.0,
    cover_image: Image.Image | None = None,
    scale: float = 1.0,
    show_beats: bool = True,
    beat_levels: list[float] | None = None,
    secondary_color: RGB | None = None,
    layout: str = "card",
    album: str = "",
    marquee_elapsed: float = 0.0,
    include_shadow: bool = False,
) -> Image.Image:
    """Renders an antialiased RGBA overlay card (with optional soft drop shadow)."""
    spec = LAYOUT_SPECS.get(layout, LAYOUT_SPECS["card"])
    s = max(0.80, min(1.40, float(scale)))

    if width == CARD_WIDTH and height == CARD_HEIGHT:
        width = round(int(spec["width"]) * s)
        height = round(int(spec["height"]) * s)

    cover_size = max(28, (round(int(spec["cover"]) * s) // 2) * 2)
    radius = max(8, round(int(spec["radius"]) * s))
    num_bars = int(spec["bars"])
    show_eyebrow = bool(spec["show_eyebrow"])
    show_album = bool(spec["show_album"]) and bool(album.strip())

    active_accent = accent_color or ACCENT_COLOR
    sec_accent = secondary_color or SECONDARY_ACCENT_COLOR
    surface, border_color, eyebrow_color, title_color, artist_color, is_light = (
        _build_card_surface(
            width=width,
            height=height,
            theme=theme,
            backdrop=backdrop,
            accent=active_accent,
            blur_backdrop=blur_backdrop,
        )
    )

    card = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    card_mask = _make_rounded_mask(width, height, radius)
    card.paste(surface, (0, 0), card_mask)

    draw = ImageDraw.Draw(card)
    # Subtle glass specular top-edge highlight
    highlight_alpha = 115 if is_light else 36
    draw.rounded_rectangle(
        (1, 1, width - 2, height - 2),
        radius=max(6, radius - 1),
        outline=(255, 255, 255, highlight_alpha),
        width=1,
    )
    draw.rounded_rectangle(
        (0, 0, width - 1, height - 1),
        radius=radius,
        outline=border_color + (220,),
        width=1,
    )

    raw_levels = beat_levels if beat_levels is not None else [0.30, 0.55, 0.78, 0.48, 0.28]
    levels = raw_levels[:num_bars]
    beat_pulse = show_beats and bool(levels) and max(levels) > 0.65

    cover_margin = (height - cover_size) // 2
    spindle_rgb = surface.getpixel((cover_margin + cover_size // 2, cover_margin + cover_size // 2))[:3]
    _paste_cover_art(
        card,
        cover_path,
        cover_margin,
        cover_margin,
        cover_size,
        accent=eyebrow_color,
        is_light=is_light,
        spin_cover=spin_cover,
        cover_angle=cover_angle,
        cover_image=cover_image,
        spindle_color=spindle_rgb,
        beat_pulse=beat_pulse,
    )

    text_x = cover_margin + cover_size + max(10, round(14 * s))
    right_pad = max(14, round(16 * s))
    viz_reserve = round((36 if layout == "compact" else 42) * s) if show_beats else 0
    max_text_w = max(60, width - text_x - viz_reserve - right_pad)

    label_font = _load_font("segoeuib.ttf", max(8, round(10 * s)))
    title_font = _load_font("segoeuib.ttf", max(11, round((14 if layout == "compact" else 15) * s)))
    artist_font = _load_font("segoeui.ttf", max(10, round((12 if layout == "compact" else 13) * s)))

    if layout == "compact":
        y_title = round(11 * s)
        y_artist = round(30 * s)
    elif layout == "expanded":
        y_eyebrow = round(13 * s)
        y_title = round(29 * s)
        y_artist = round(51 * s)
        y_album = round(71 * s)
    else:
        y_eyebrow = round(12 * s)
        y_title = round(28 * s)
        y_artist = round(50 * s)

    if show_eyebrow:
        label_text = _truncate_text(draw, label.upper(), label_font, max_text_w)
        draw.text((text_x, y_eyebrow), label_text, font=label_font, fill=eyebrow_color + (255,))

    _draw_marquee_title(
        card=card,
        x=text_x,
        y=y_title,
        max_w=max_text_w,
        text=title.strip() or "Unknown Track",
        font=title_font,
        color=title_color,
        elapsed=marquee_elapsed,
    )

    artist_text = _truncate_text(draw, artist.strip() or "Unknown Artist", artist_font, max_text_w)
    draw.text((text_x, y_artist), artist_text, font=artist_font, fill=artist_color + (255,))

    if show_album:
        album_font = _load_font("segoeui.ttf", max(9, round(11 * s)))
        album_text = _truncate_text(draw, album.strip(), album_font, max_text_w)
        album_col = interpolate_color(artist_color, eyebrow_color, 0.2)
        draw.text((text_x, y_album), album_text, font=album_font, fill=album_col + (210,))

    adapted_sec = _adapt_accent_for_surface(sec_accent, is_light=is_light)
    if show_beats:
        max_bar_h = max(14, round((26 if layout == "compact" else (48 if layout == "expanded" else 38)) * s))
        _draw_beat_bars(
            draw=draw,
            width=width,
            height=height,
            scale=s,
            levels=levels,
            primary_color=eyebrow_color,
            secondary_color=adapted_sec,
            is_light=is_light,
            max_h_override=max_bar_h,
        )

    if include_shadow:
        return _apply_shadow(card, radius=radius, scale=s)
    return card


@dataclass
class _OverlayPayload:
    title: str
    artist: str
    album: str
    cover_path: str | None
    position: str
    duration_ms: int
    label: str
    theme: str
    spin_cover: bool
    opacity: float
    scale: float
    margin_x: int
    margin_y: int
    show_beats: bool
    layout: str
    slide_animation: bool


class OverlayNotifier:
    """Non-activating, click-through RGBA layered overlay for gaming and fullscreen apps."""

    FADE_IN_DURATION = 0.24
    FADE_OUT_DURATION = 0.22
    FRAME_TICK_SECONDS = 0.04
    SPIN_DEGREES_PER_SEC = 72.0

    def __init__(self) -> None:
        self._queue: queue.Queue[_OverlayPayload | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run_tk_loop, name="OverlayUI", daemon=True
        )
        self._thread.start()
        self._ready_event.wait(timeout=3.0)

    def show(
        self,
        title: str,
        artist: str,
        cover_path: str | None = None,
        position: str = "bottom_right",
        duration_ms: int = 4000,
        label: str = "NOW PLAYING",
        theme: str = "adaptive_blend",
        spin_cover: bool = True,
        opacity: float = 0.88,
        scale: float = 1.0,
        margin_x: int = 24,
        margin_y: int = 56,
        show_beats: bool = True,
        layout: str = "card",
        album: str = "",
        slide_animation: bool = True,
    ) -> None:
        if self._stop_event.is_set():
            return
        clamped_opacity = round(max(0.60, min(1.00, float(opacity))), 2)
        clamped_scale = round(max(0.80, min(1.40, float(scale))), 2)
        clamped_mx = max(0, min(300, int(margin_x)))
        clamped_my = max(0, min(300, int(margin_y)))
        self._queue.put(
            _OverlayPayload(
                title=title,
                artist=artist,
                album=album,
                cover_path=cover_path,
                position=position,
                duration_ms=max(1000, int(duration_ms)),
                label=label,
                theme=theme,
                spin_cover=bool(spin_cover),
                opacity=clamped_opacity,
                scale=clamped_scale,
                margin_x=clamped_mx,
                margin_y=clamped_my,
                show_beats=bool(show_beats),
                layout=layout if layout in LAYOUT_SPECS else "card",
                slide_animation=bool(slide_animation),
            )
        )

    def close(self) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        self._queue.put(None)
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _compute_origin(
        self,
        screen_w: int,
        screen_h: int,
        position: str,
        card_w: int = CARD_WIDTH,
        card_h: int = CARD_HEIGHT,
        margin_x: int = 24,
        margin_y: int = 56,
    ) -> tuple[int, int]:
        if position == "top_left":
            return margin_x, margin_y
        if position == "top_right":
            return max(0, screen_w - card_w - margin_x), margin_y
        if position == "bottom_left":
            return margin_x, max(0, screen_h - card_h - margin_y)
        return (
            max(0, screen_w - card_w - margin_x),
            max(0, screen_h - card_h - margin_y),
        )

    def _run_tk_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long

        root: tk.Tk | None = None
        top_hwnd = 0
        presenter: _LayeredWindowPresenter | None = None

        try:
            root = tk.Tk()
            root.overrideredirect(True)
            root.geometry("1x1+-10000+-10000")
            root.update_idletasks()

            hwnd = root.winfo_id()
            parent = user32.GetParent(hwnd)
            top_hwnd = parent if parent else hwnd

            ex_style = user32.GetWindowLongW(top_hwnd, GWL_EXSTYLE)
            ex_style |= (
                WS_EX_TOPMOST
                | WS_EX_TOOLWINDOW
                | WS_EX_NOACTIVATE
                | WS_EX_TRANSPARENT
                | WS_EX_LAYERED
            )
            user32.SetWindowLongW(top_hwnd, GWL_EXSTYLE, ex_style)
            presenter = _LayeredWindowPresenter()
            presenter.present(
                top_hwnd,
                Image.new("RGBA", (1, 1), (0, 0, 0, 0)),
                x=-10000,
                y=-10000,
                alpha=0.0,
                show=False,
            )
            presenter.hide(top_hwnd)
        except Exception:
            logger.exception("Failed to initialize RGBA layered overlay window")
            if presenter is not None:
                presenter.close()
            self._ready_event.set()
            return

        state: dict[str, object] = {
            "visible": False,
            "phase": "idle",  # idle | fade_in | hold | fade_out
            "alpha": 0.0,
            "max_alpha": 0.88,
            "card_w": CARD_WIDTH,
            "card_h": CARD_HEIGHT,
            "shadow_pad": 14,
            "target_x": 0,
            "target_y": 0,
            "slide_dx": 0,
            "cur_dx": 0,
            "phase_started_at": 0.0,
            "hide_at": 0.0,
            "shown_at": 0.0,
            "last_topmost_at": 0.0,
            "last_frame_at": 0.0,
            "last_image": None,
            "marquee_needed": False,
            "payload": None,
            "backdrop": None,
            "cover_image": None,
            "palette": (ACCENT_COLOR, SECONDARY_ACCENT_COLOR),
        }

        beat_meter = AudioBeatMeter(num_bars=5)

        def steady_accent(payload: _OverlayPayload) -> RGB:
            p1, _p2 = state["palette"]  # type: ignore[misc]
            return p1 if payload.theme != "dark" else ACCENT_COLOR

        def render_card_image(
            payload: _OverlayPayload,
            cover_angle: float,
            beat_levels: list[float] | None,
            elapsed: float,
        ) -> Image.Image:
            card_w = int(state["card_w"])  # type: ignore[arg-type]
            card_h = int(state["card_h"])  # type: ignore[arg-type]
            _p1, p2 = state["palette"]  # type: ignore[misc]
            return render_overlay_card(
                title=payload.title,
                artist=payload.artist,
                cover_path=payload.cover_path,
                label=payload.label,
                width=card_w,
                height=card_h,
                theme=payload.theme,
                backdrop=state["backdrop"],  # type: ignore[arg-type]
                accent_color=steady_accent(payload),
                blur_backdrop=False,
                spin_cover=payload.spin_cover,
                cover_angle=cover_angle,
                cover_image=state["cover_image"],  # type: ignore[arg-type]
                scale=payload.scale,
                show_beats=payload.show_beats,
                beat_levels=beat_levels,
                secondary_color=p2 if payload.theme != "dark" else SECONDARY_ACCENT_COLOR,
                layout=payload.layout,
                album=payload.album,
                marquee_elapsed=elapsed,
                include_shadow=True,
            )

        def push_window(alpha: float, dx: int, show: bool = False) -> None:
            img = state["last_image"]
            if not isinstance(img, Image.Image) or presenter is None:
                return
            pad = int(state["shadow_pad"])  # type: ignore[arg-type]
            wx = int(state["target_x"]) + dx - pad  # type: ignore[arg-type]
            wy = int(state["target_y"]) - pad  # type: ignore[arg-type]
            presenter.present(top_hwnd, img, x=wx, y=wy, alpha=alpha, show=show)

        def present_payload(payload: _OverlayPayload) -> None:
            screen_w = root.winfo_screenwidth()
            screen_h = root.winfo_screenheight()
            card_w, card_h, cover_size = get_layout_dimensions(payload.layout, payload.scale)
            pad = max(10, round(14 * payload.scale))
            state["card_w"] = card_w
            state["card_h"] = card_h
            state["shadow_pad"] = pad

            tx, ty = self._compute_origin(
                screen_w,
                screen_h,
                payload.position,
                card_w=card_w,
                card_h=card_h,
                margin_x=payload.margin_x,
                margin_y=payload.margin_y,
            )
            state["target_x"] = tx
            state["target_y"] = ty

            slide_dist = round(22 * payload.scale) if payload.slide_animation else 0
            slide_sign = -1 if payload.position.endswith("_left") else 1
            state["slide_dx"] = slide_sign * slide_dist

            if payload.theme == "adaptive_blend":
                if not state["visible"] or state["backdrop"] is None:
                    raw_bg = capture_screen_region(tx, ty, card_w, card_h)
                    state["backdrop"] = (
                        raw_bg.filter(ImageFilter.GaussianBlur(radius=14))
                        if raw_bg is not None
                        else None
                    )
            else:
                state["backdrop"] = None

            palette = extract_track_palette(
                cover_path=payload.cover_path,
                backdrop=state["backdrop"],  # type: ignore[arg-type]
            )
            state["palette"] = palette
            state["payload"] = payload
            state["cover_image"] = _load_cover_square(payload.cover_path, cover_size)
            state["max_alpha"] = payload.opacity
            state["marquee_needed"] = len(payload.title.strip()) > 22

            initial_beats = beat_meter.sample(0.0) if payload.show_beats else None
            state["last_image"] = render_card_image(
                payload,
                cover_angle=0.0,
                beat_levels=initial_beats,
                elapsed=0.0,
            )

            now = time.monotonic()
            was_visible = bool(state["visible"])
            start_dx = 0 if was_visible else int(state["slide_dx"])  # type: ignore[arg-type]
            start_alpha = float(state["alpha"]) if was_visible else 0.0  # type: ignore[arg-type]

            state["visible"] = True
            state["shown_at"] = now
            state["phase_started_at"] = now
            state["last_frame_at"] = now
            state["hide_at"] = now + (payload.duration_ms / 1000.0)
            state["last_topmost_at"] = now
            state["cur_dx"] = start_dx

            push_window(alpha=start_alpha, dx=start_dx, show=True)

            if state["phase"] in ("idle", "fade_out"):
                state["phase"] = "fade_in"
                if not payload.slide_animation:
                    state["cur_dx"] = 0
            elif state["phase"] == "hold":
                state["alpha"] = state["max_alpha"]
                state["cur_dx"] = 0
                push_window(alpha=payload.opacity, dx=0, show=False)

        def cleanup_tk() -> None:
            beat_meter.close()
            if presenter is not None:
                presenter.close()
            state["last_image"] = None
            state["backdrop"] = None
            state["cover_image"] = None
            state["payload"] = None
            try:
                root.destroy()
            except Exception:
                pass

        def tick() -> None:
            if self._stop_event.is_set():
                cleanup_tk()
                return

            latest_payload: _OverlayPayload | None = None
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    cleanup_tk()
                    return
                latest_payload = item

            if latest_payload is not None:
                present_payload(latest_payload)

            now = time.monotonic()
            phase = state["phase"]
            max_alpha = float(state["max_alpha"])  # type: ignore[arg-type]
            payload = state["payload"]
            spinning = isinstance(payload, _OverlayPayload) and payload.spin_cover
            showing_beats = isinstance(payload, _OverlayPayload) and payload.show_beats
            animating = spinning or showing_beats or bool(state["marquee_needed"])

            frame_updated = False
            if state["visible"] and isinstance(payload, _OverlayPayload) and animating:
                elapsed = now - float(state["shown_at"])  # type: ignore[arg-type]
                if (now - float(state["last_frame_at"])) >= self.FRAME_TICK_SECONDS:  # type: ignore[arg-type]
                    angle = (elapsed * self.SPIN_DEGREES_PER_SEC) % 360.0 if spinning else 0.0
                    levels = beat_meter.sample(elapsed) if showing_beats else None
                    state["last_image"] = render_card_image(
                        payload,
                        cover_angle=angle,
                        beat_levels=levels,
                        elapsed=elapsed,
                    )
                    state["last_frame_at"] = now
                    frame_updated = True

            if phase == "fade_in":
                p_elapsed = now - float(state["phase_started_at"])  # type: ignore[arg-type]
                t = min(1.0, p_elapsed / self.FADE_IN_DURATION)
                eased = 1.0 - ((1.0 - t) ** 3)
                alpha = max_alpha * eased
                dx = round(int(state["slide_dx"]) * (1.0 - eased))  # type: ignore[arg-type]
                state["alpha"] = alpha
                state["cur_dx"] = dx
                push_window(alpha=alpha, dx=dx, show=False)
                if t >= 1.0:
                    state["phase"] = "hold"
                    state["alpha"] = max_alpha
                    state["cur_dx"] = 0
            elif phase == "hold":
                if frame_updated:
                    push_window(alpha=max_alpha, dx=0, show=False)
                if (now - float(state["last_topmost_at"])) >= 0.5:  # type: ignore[arg-type]
                    if presenter is not None:
                        presenter.assert_topmost(top_hwnd)
                    state["last_topmost_at"] = now
                if now >= float(state["hide_at"]):  # type: ignore[arg-type]
                    state["phase"] = "fade_out"
                    state["phase_started_at"] = now
            elif phase == "fade_out":
                p_elapsed = now - float(state["phase_started_at"])  # type: ignore[arg-type]
                t = min(1.0, p_elapsed / self.FADE_OUT_DURATION)
                eased = t * t
                alpha = max(0.0, max_alpha * (1.0 - eased))
                dx = round(int(state["slide_dx"]) * eased)  # type: ignore[arg-type]
                state["alpha"] = alpha
                state["cur_dx"] = dx
                push_window(alpha=alpha, dx=dx, show=False)
                if t >= 1.0:
                    state["phase"] = "idle"
                    state["visible"] = False
                    state["backdrop"] = None
                    state["cover_image"] = None
                    state["last_image"] = None
                    if presenter is not None:
                        presenter.hide(top_hwnd)

            if state["phase"] in ("fade_in", "fade_out"):
                delay = 20
            elif state["visible"] and animating:
                delay = 40
            else:
                delay = 50
            root.after(delay, tick)

        self._ready_event.set()
        root.after(50, tick)
        try:
            root.mainloop()
        except Exception:
            logger.exception("Overlay Tk loop exited unexpectedly")
        finally:
            state.clear()
            del root
