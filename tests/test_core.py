import ctypes
import io
import tempfile
import time
import unittest
from ctypes import wintypes
from pathlib import Path

from PIL import Image

from audio_meter import compute_beat_bars
from config import AppConfig, load_config, save_config
from media_controls import GlobalHotkeyListener
from media_listener import (
    TrackDeduplicator,
    TrackInfo,
    matches_source_filter,
    save_cover_image,
)
from overlay import (
    OverlayNotifier,
    compute_marquee_offset,
    extract_track_palette,
    interpolate_color,
    is_fullscreen_app_active,
    render_overlay_card,
)
from settings_window import SettingsAPI
from tray import create_tray_icon_image


def _make_png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="JPEG")
    return buf.getvalue()


class TestConfig(unittest.TestCase):
    def test_load_save_roundtrip_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            default_cfg = load_config(cfg_path)
            self.assertTrue(default_cfg.enabled)
            self.assertEqual(default_cfg.source_filter, "youtube_music")
            self.assertEqual(default_cfg.debounce_ms, 400)
            self.assertTrue(default_cfg.silent)
            self.assertEqual(default_cfg.notification_mode, "overlay")
            self.assertEqual(default_cfg.overlay_position, "bottom_right")
            self.assertEqual(default_cfg.overlay_duration_ms, 4000)
            self.assertEqual(default_cfg.overlay_theme, "adaptive_blend")
            self.assertTrue(default_cfg.spin_cover)
            self.assertTrue(default_cfg.global_hotkeys)
            self.assertEqual(default_cfg.overlay_opacity, 0.88)
            self.assertEqual(default_cfg.overlay_scale, 1.0)
            self.assertEqual(default_cfg.overlay_margin_x, 24)
            self.assertEqual(default_cfg.overlay_margin_y, 56)
            self.assertTrue(default_cfg.show_beats)
            self.assertEqual(default_cfg.overlay_layout, "card")
            self.assertTrue(default_cfg.slide_animation)

            custom = AppConfig(
                enabled=False,
                source_filter="pwa_only",
                debounce_ms=250,
                silent=False,
                notification_mode="auto",
                overlay_position="top_left",
                overlay_duration_ms=5500,
                overlay_theme="album_color",
                spin_cover=False,
                global_hotkeys=False,
                overlay_opacity=0.74,
                overlay_scale=1.25,
                overlay_margin_x=40,
                overlay_margin_y=80,
                show_beats=False,
                overlay_layout="compact",
                slide_animation=False,
            )
            save_config(custom, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded, custom)

            cfg_path.write_text("{corrupt json", encoding="utf-8")
            self.assertEqual(load_config(cfg_path), AppConfig())

            cfg_path.write_text(
                '{"source_filter": "invalid", "debounce_ms": -10, "notification_mode": "bad", "overlay_position": "center", "overlay_duration_ms": 100, "overlay_theme": "neon", "overlay_opacity": 0.1, "overlay_scale": 0.2, "overlay_margin_x": -5, "overlay_margin_y": 999, "overlay_layout": "giant"}',
                encoding="utf-8",
            )
            normalized = load_config(cfg_path)
            self.assertEqual(normalized.source_filter, "youtube_music")
            self.assertEqual(normalized.debounce_ms, 0)
            self.assertEqual(normalized.notification_mode, "overlay")
            self.assertEqual(normalized.overlay_position, "bottom_right")
            self.assertEqual(normalized.overlay_duration_ms, 1000)
            self.assertEqual(normalized.overlay_theme, "adaptive_blend")
            self.assertEqual(normalized.overlay_opacity, 0.60)
            self.assertEqual(normalized.overlay_scale, 0.80)
            self.assertEqual(normalized.overlay_margin_x, 0)
            self.assertEqual(normalized.overlay_margin_y, 300)
            self.assertEqual(normalized.overlay_layout, "card")

            cfg_path.write_text('{"overlay_opacity": 1.5, "overlay_scale": 2.0}', encoding="utf-8")
            high_norm = load_config(cfg_path)
            self.assertEqual(high_norm.overlay_opacity, 1.00)
            self.assertEqual(high_norm.overlay_scale, 1.40)


class TestSourceFilter(unittest.TestCase):
    def test_source_filter_modes(self) -> None:
        self.assertTrue(matches_source_filter("Spotify.exe", "all"))
        self.assertFalse(matches_source_filter("Spotify.exe", "youtube_music"))
        self.assertFalse(matches_source_filter("Spotify.exe", "pwa_only"))

        self.assertTrue(matches_source_filter("chrome.exe", "youtube_music"))
        self.assertTrue(matches_source_filter("msedge.exe", "youtube_music"))
        self.assertFalse(matches_source_filter("chrome.exe", "pwa_only"))

        self.assertTrue(matches_source_filter("msedge._crx_cinhimbnkkaeohfgghhklpknlkffjgod", "pwa_only"))
        self.assertTrue(matches_source_filter("YouTubeMusicDesktop.exe", "pwa_only"))
        self.assertTrue(matches_source_filter("com.github.th-ch.youtube-music", "pwa_only"))
        self.assertTrue(matches_source_filter("pythonw.exe", "pwa_only"))
        self.assertTrue(matches_source_filter("msedgewebview2.exe", "pwa_only"))
        self.assertTrue(matches_source_filter("pythonw.exe", "youtube_music"))


class TestDeduplicator(unittest.TestCase):
    def test_dedup_and_delayed_cover(self) -> None:
        dedup = TrackDeduplicator(cover_grace_seconds=5.0)
        t1_no_cover = TrackInfo("Song A", "Artist 1", "", "chrome.exe", None, None)
        t1_with_cover = TrackInfo("Song A", "Artist 1", "", "chrome.exe", "cover_1.png", "1")
        t2 = TrackInfo("Song B", "Artist 2", "", "chrome.exe", "cover_2.png", "2")

        self.assertTrue(dedup.should_emit(t1_no_cover, now=10.0))
        self.assertFalse(dedup.should_emit(t1_no_cover, now=11.0))
        # Delayed cover within grace window emits once
        self.assertTrue(dedup.should_emit(t1_with_cover, now=12.0))
        # Repeat with cover does not emit again
        self.assertFalse(dedup.should_emit(t1_with_cover, now=13.0))
        # New song always emits
        self.assertTrue(dedup.should_emit(t2, now=14.0))

    def test_delayed_cover_expired(self) -> None:
        dedup = TrackDeduplicator(cover_grace_seconds=5.0)
        t1_no_cover = TrackInfo("Song A", "Artist 1", "", "chrome.exe", None, None)
        t1_with_cover = TrackInfo("Song A", "Artist 1", "", "chrome.exe", "cover_1.png", "1")

        self.assertTrue(dedup.should_emit(t1_no_cover, now=10.0))
        self.assertFalse(dedup.should_emit(t1_with_cover, now=16.0))


class TestCoverCache(unittest.TestCase):
    def test_save_cover_image_and_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            raw1 = _make_png_bytes((255, 0, 0))
            path1, hash1 = save_cover_image(raw1, cache_dir=cache_dir, max_files=2)
            self.assertIsNotNone(path1)
            self.assertIsNotNone(hash1)
            self.assertTrue(Path(path1).is_file())
            self.assertTrue(path1.endswith(".png"))

            # Identical bytes return same hash and path
            path1_again, hash1_again = save_cover_image(raw1, cache_dir=cache_dir, max_files=2)
            self.assertEqual(path1, path1_again)
            self.assertEqual(hash1, hash1_again)

            # Writing more than max_files prunes older entries
            save_cover_image(_make_png_bytes((0, 255, 0)), cache_dir=cache_dir, max_files=2)
            save_cover_image(_make_png_bytes((0, 0, 255)), cache_dir=cache_dir, max_files=2)
            files = list(cache_dir.glob("cover_*.png"))
            self.assertEqual(len(files), 2)


class TestTrayIcon(unittest.TestCase):
    def test_icon_generation(self) -> None:
        img_on = create_tray_icon_image(enabled=True)
        img_off = create_tray_icon_image(enabled=False)
        self.assertEqual(img_on.size, (64, 64))
        self.assertEqual(img_off.size, (64, 64))


class TestOverlay(unittest.TestCase):
    def test_render_overlay_card_with_and_without_cover(self) -> None:
        card_no_cover = render_overlay_card(
            title="A Very Long Song Title That Should Truncate Gracefully",
            artist="Some Artist Name",
            cover_path=None,
        )
        self.assertEqual(card_no_cover.size, (360, 88))
        self.assertGreater(len(card_no_cover.getcolors(maxcolors=256 * 256) or []), 2)

        with tempfile.TemporaryDirectory() as tmp:
            cover_file = Path(tmp) / "cover.png"
            Image.new("RGB", (100, 60), (200, 40, 80)).save(cover_file, format="PNG")
            card_with_cover = render_overlay_card(
                title="Track With Cover",
                artist="Artist",
                cover_path=str(cover_file),
            )
            self.assertEqual(card_with_cover.size, (360, 88))
            self.assertGreater(len(card_with_cover.getcolors(maxcolors=256 * 256) or []), 3)

    def test_is_fullscreen_app_active_returns_bool(self) -> None:
        result = is_fullscreen_app_active()
        self.assertIsInstance(result, bool)

    def test_interpolate_color(self) -> None:
        self.assertEqual(interpolate_color((0, 100, 200), (100, 200, 250), 0.0), (0, 100, 200))
        self.assertEqual(interpolate_color((0, 100, 200), (100, 200, 250), 1.0), (100, 200, 250))
        self.assertEqual(interpolate_color((0, 100, 200), (100, 200, 250), 0.5), (50, 150, 225))
        self.assertEqual(interpolate_color((0, 100, 200), (100, 200, 250), -0.5), (0, 100, 200))
        self.assertEqual(interpolate_color((0, 100, 200), (100, 200, 250), 2.0), (100, 200, 250))

    def test_extract_track_palette_variants(self) -> None:
        default_p1, default_p2 = extract_track_palette(cover_path=None, backdrop=None)
        self.assertNotEqual(default_p1, default_p2)

        with tempfile.TemporaryDirectory() as tmp:
            # Colorful cover with cyan + magenta
            colorful = Image.new("RGB", (64, 64), (20, 200, 230))
            for x in range(32, 64):
                for y in range(64):
                    colorful.putpixel((x, y), (235, 45, 145))
            colorful_path = Path(tmp) / "colorful.png"
            colorful.save(colorful_path, format="PNG")
            c1, c2 = extract_track_palette(cover_path=str(colorful_path))
            self.assertNotEqual(c1, c2)

            # Monochrome gray cover falls back to default or backdrop
            mono = Image.new("RGB", (48, 48), (128, 128, 128))
            mono_path = Path(tmp) / "mono.png"
            mono.save(mono_path, format="PNG")
            m1, m2 = extract_track_palette(cover_path=str(mono_path))
            self.assertEqual((m1, m2), (default_p1, default_p2))

    def test_render_overlay_themes_and_contrast(self) -> None:
        bright_bg = Image.new("RGB", (360, 88), (245, 246, 250))
        dark_bg = Image.new("RGB", (360, 88), (15, 18, 28))

        def _lum(px: tuple[int, ...]) -> float:
            return 0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]

        light_card = render_overlay_card(
            title="Bright App Song",
            artist="Artist",
            theme="adaptive_blend",
            backdrop=bright_bg,
            accent_color=(0, 140, 255),
        )
        self.assertGreater(_lum(light_card.getpixel((345, 44))), 170)
        text_lums_light = [
            _lum(light_card.getpixel((x, y)))
            for x in range(90, 250, 2)
            for y in range(32, 68, 2)
        ]
        self.assertLess(min(text_lums_light), 90)

        dark_card = render_overlay_card(
            title="Dark Game Song",
            artist="Artist",
            theme="adaptive_blend",
            backdrop=dark_bg,
            accent_color=(255, 80, 120),
        )
        self.assertLess(_lum(dark_card.getpixel((345, 44))), 80)
        text_lums_dark = [
            _lum(dark_card.getpixel((x, y)))
            for x in range(90, 250, 2)
            for y in range(32, 68, 2)
        ]
        self.assertGreater(max(text_lums_dark), 190)

        album_card = render_overlay_card(
            title="Album Color",
            artist="Artist",
            theme="album_color",
            accent_color=(80, 180, 255),
        )
        classic_card = render_overlay_card(
            title="Classic Dark",
            artist="Artist",
            theme="dark",
        )
        scaled_card = render_overlay_card(
            title="Scaled Card",
            artist="Artist",
            theme="dark",
            scale=1.25,
        )
        self.assertEqual(album_card.size, (360, 88))
        self.assertEqual(classic_card.size, (360, 88))
        self.assertEqual(scaled_card.size, (450, 110))

    def test_beat_visualizer_bars_and_rendering(self) -> None:
        quiet = compute_beat_bars(peak=0.0, phase=1.0, num_bars=5)
        loud = compute_beat_bars(peak=0.9, phase=1.0, num_bars=5)
        self.assertEqual(len(quiet), 5)
        self.assertEqual(len(loud), 5)
        for v in quiet + loud:
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)
        self.assertGreater(sum(loud), sum(quiet))

        card_with_beats = render_overlay_card(
            title="Beat Track",
            artist="Artist",
            theme="dark",
            show_beats=True,
            beat_levels=[0.2, 0.9, 0.6, 0.8, 0.3],
        )
        card_no_beats = render_overlay_card(
            title="Beat Track",
            artist="Artist",
            theme="dark",
            show_beats=False,
        )
        self.assertEqual(card_with_beats.size, (360, 88))
        self.assertNotEqual(card_with_beats.tobytes(), card_no_beats.tobytes())

    def test_layouts_shadow_and_marquee(self) -> None:
        compact = render_overlay_card("Compact", "Artist", layout="compact")
        card = render_overlay_card("Card", "Artist", layout="card")
        expanded = render_overlay_card("Expanded", "Artist", layout="expanded", album="Album")
        self.assertEqual(compact.size, (312, 62))
        self.assertEqual(card.size, (360, 88))
        self.assertEqual(expanded.size, (404, 112))
        self.assertEqual(card.mode, "RGBA")

        shadowed = render_overlay_card("Shadow", "Artist", include_shadow=True)
        self.assertEqual(shadowed.size, (388, 116))
        self.assertEqual(shadowed.getpixel((0, 0))[3], 0)

        self.assertEqual(compute_marquee_offset(100.0, 150.0, elapsed=2.0), 0.0)
        self.assertEqual(compute_marquee_offset(250.0, 150.0, elapsed=0.5), 0.0)
        self.assertGreater(compute_marquee_offset(250.0, 150.0, elapsed=2.5), 0.0)

    def test_spinning_cover_wheel_rotates_pixels(self) -> None:
        asymmetric = Image.new("RGB", (64, 64), (20, 30, 60))
        for x in range(32, 64):
            for y in range(32):
                asymmetric.putpixel((x, y), (255, 70, 120))

        card_0 = render_overlay_card(
            title="Spin Test",
            artist="Artist",
            theme="dark",
            spin_cover=True,
            cover_angle=0.0,
            cover_image=asymmetric,
        )
        card_90 = render_overlay_card(
            title="Spin Test",
            artist="Artist",
            theme="dark",
            spin_cover=True,
            cover_angle=90.0,
            cover_image=asymmetric,
        )
        self.assertEqual(card_0.size, (360, 88))
        self.assertNotEqual(card_0.tobytes(), card_90.tobytes())

        card_static = render_overlay_card(
            title="Static Test",
            artist="Artist",
            theme="dark",
            spin_cover=False,
            cover_image=asymmetric,
        )
        self.assertEqual(card_static.size, (360, 88))
        self.assertNotEqual(card_0.tobytes(), card_static.tobytes())

    def test_overlay_window_becomes_visible(self) -> None:
        notifier = OverlayNotifier()
        try:
            notifier.show("Visible Test", "Artist", duration_ms=1000)
            time.sleep(0.35)

            user32 = ctypes.windll.user32
            pid = ctypes.windll.kernel32.GetCurrentProcessId()
            visible_flags: list[int] = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            def _enum_cb(hwnd, _):
                wpid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                if wpid.value == pid:
                    cls = ctypes.create_unicode_buffer(64)
                    user32.GetClassNameW(hwnd, cls, 64)
                    if "Tk" in cls.value:
                        visible_flags.append(int(user32.IsWindowVisible(hwnd)))
                return True

            user32.EnumWindows(_enum_cb, 0)
            self.assertTrue(any(v == 1 for v in visible_flags), f"Expected visible Tk window, got {visible_flags}")
        finally:
            notifier.close()


class TestMediaControls(unittest.TestCase):
    def test_global_hotkey_listener_start_stop(self) -> None:
        listener = GlobalHotkeyListener(
            on_play_pause=lambda: None,
            on_next=lambda: None,
            on_previous=lambda: None,
        )
        self.assertFalse(listener.is_running())
        listener.start()
        self.assertTrue(listener.is_running())
        listener.stop()
        self.assertFalse(listener.is_running())


class TestSettingsAPI(unittest.TestCase):
    def test_get_update_preview_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig()
            state = {
                "autostart": False,
                "config_changed": 0,
                "preview": 0,
                "filter_changed": 0,
                "hotkeys": [],
            }

            api = SettingsAPI(
                config=cfg,
                on_config_changed=lambda: state.__setitem__("config_changed", state["config_changed"] + 1),
                on_preview=lambda: state.__setitem__("preview", state["preview"] + 1),
                on_hotkeys_toggled=lambda val: state["hotkeys"].append(val),
                on_source_filter_changed=lambda: state.__setitem__("filter_changed", state["filter_changed"] + 1),
                config_path=cfg_path,
                autostart_getter=lambda: state["autostart"],
                autostart_setter=lambda val: state.__setitem__("autostart", val),
            )

            initial = api.get_settings()
            self.assertEqual(initial["overlay_opacity"], 0.88)
            self.assertFalse(initial["autostart"])

            updated = api.update_settings(
                {
                    "enabled": False,
                    "source_filter": "all",
                    "overlay_position": "top_left",
                    "overlay_duration_ms": 7500,
                    "overlay_opacity": 0.72,
                    "overlay_scale": 1.25,
                    "overlay_margin_x": 48,
                    "overlay_margin_y": 96,
                    "global_hotkeys": False,
                    "spin_cover": False,
                    "show_beats": False,
                    "overlay_layout": "expanded",
                    "slide_animation": False,
                    "autostart": True,
                }
            )
            self.assertFalse(updated["enabled"])
            self.assertEqual(updated["source_filter"], "all")
            self.assertEqual(updated["overlay_position"], "top_left")
            self.assertEqual(updated["overlay_duration_ms"], 7500)
            self.assertEqual(updated["overlay_opacity"], 0.72)
            self.assertEqual(updated["overlay_scale"], 1.25)
            self.assertEqual(updated["overlay_margin_x"], 48)
            self.assertEqual(updated["overlay_margin_y"], 96)
            self.assertFalse(updated["global_hotkeys"])
            self.assertFalse(updated["spin_cover"])
            self.assertFalse(updated["show_beats"])
            self.assertEqual(updated["overlay_layout"], "expanded")
            self.assertFalse(updated["slide_animation"])
            self.assertTrue(updated["autostart"])
            self.assertEqual(state["config_changed"], 1)
            self.assertEqual(state["filter_changed"], 1)
            self.assertEqual(state["hotkeys"], [False])
            reloaded = load_config(cfg_path)
            self.assertEqual(reloaded.overlay_opacity, 0.72)
            self.assertEqual(reloaded.overlay_scale, 1.25)
            self.assertEqual(reloaded.overlay_margin_x, 48)
            self.assertEqual(reloaded.overlay_margin_y, 96)

            self.assertTrue(api.preview_popup())
            self.assertEqual(state["preview"], 1)

            reset = api.reset_defaults()
            self.assertTrue(reset["enabled"])
            self.assertEqual(reset["source_filter"], "youtube_music")
            self.assertEqual(reset["overlay_position"], "bottom_right")
            self.assertEqual(reset["overlay_opacity"], 0.88)
            self.assertTrue(reset["global_hotkeys"])
            self.assertEqual(state["hotkeys"], [False, True])
            self.assertEqual(state["filter_changed"], 2)
            self.assertEqual(state["config_changed"], 2)


if __name__ == "__main__":
    unittest.main()
