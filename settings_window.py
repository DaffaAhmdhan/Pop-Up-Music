from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import webview

from config import (
    AppConfig,
    is_autostart_enabled,
    save_config,
    set_autostart,
)
from player_window import apply_window_icon

logger = logging.getLogger(__name__)

SETTINGS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>PopUp Music — Settings</title>
<style>
  :root {
    --bg: #111216;
    --card: #1a1c23;
    --card-hover: #21242d;
    --border: #2a2d38;
    --text: #f3f4f6;
    --muted: #9ca3af;
    --accent: #ff3b5c;
    --accent-hover: #ff5470;
    --track: #2e3240;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    font-size: 13px;
    line-height: 1.45;
    user-select: none;
  }
  .wrap {
    max-width: 520px;
    margin: 0 auto;
    padding: 20px 20px 84px;
  }
  header {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    margin-bottom: 16px;
  }
  h1 {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .status {
    font-size: 12px;
    color: #34d399;
    opacity: 0;
    transition: opacity 0.2s ease;
  }
  .status.visible { opacity: 1; }
  .section {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
    margin-bottom: 14px;
  }
  .section-title {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--accent);
    margin: 0 0 10px;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 9px 0;
    border-top: 1px solid rgba(255, 255, 255, 0.05);
  }
  .row:first-of-type { border-top: none; padding-top: 2px; }
  .row:last-of-type { padding-bottom: 2px; }
  .row-col {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px 0;
    border-top: 1px solid rgba(255, 255, 255, 0.05);
  }
  .row-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .label {
    font-weight: 500;
    color: var(--text);
  }
  .sub {
    display: block;
    font-size: 11.5px;
    color: var(--muted);
    margin-top: 1px;
  }
  .value-pill {
    font-variant-numeric: tabular-nums;
    font-size: 12px;
    font-weight: 600;
    color: var(--text);
    background: #252834;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 2px 8px;
  }
  select {
    background: #14161c;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 6px 10px;
    font-family: inherit;
    font-size: 12.5px;
    min-width: 195px;
    outline: none;
    cursor: pointer;
  }
  select:focus { border-color: var(--accent); }
  .switch {
    position: relative;
    display: inline-block;
    width: 40px;
    height: 22px;
    flex-shrink: 0;
  }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider {
    position: absolute;
    inset: 0;
    background: var(--track);
    border-radius: 999px;
    cursor: pointer;
    transition: background 0.16s ease;
  }
  .slider::before {
    content: "";
    position: absolute;
    width: 16px;
    height: 16px;
    left: 3px;
    top: 3px;
    background: #ffffff;
    border-radius: 50%;
    transition: transform 0.16s ease;
  }
  .switch input:checked + .slider { background: var(--accent); }
  .switch input:checked + .slider::before { transform: translateX(18px); }
  input[type="range"] {
    width: 100%;
    accent-color: var(--accent);
    cursor: pointer;
    margin: 2px 0 0;
  }
  .corner-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    padding: 8px;
    background: #14161c;
    border: 1px solid var(--border);
    border-radius: 8px;
  }
  .corner-btn {
    background: #1d2029;
    color: var(--muted);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 9px 10px;
    font-family: inherit;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.14s ease;
  }
  .corner-btn:hover { background: var(--card-hover); color: var(--text); }
  .corner-btn.active {
    background: rgba(255, 59, 92, 0.16);
    border-color: var(--accent);
    color: var(--text);
    font-weight: 600;
  }
  footer {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    background: rgba(17, 18, 22, 0.96);
    border-top: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
  }
  .btn {
    border-radius: 7px;
    padding: 8px 14px;
    font-family: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    border: 1px solid var(--border);
    transition: background 0.14s ease;
  }
  .btn-secondary {
    background: var(--card);
    color: var(--text);
  }
  .btn-secondary:hover { background: var(--card-hover); }
  .btn-primary {
    background: var(--accent);
    border-color: var(--accent);
    color: #ffffff;
  }
  .btn-primary:hover { background: var(--accent-hover); }
</style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>PopUp Music Settings</h1>
      <span id="saveStatus" class="status">Saved</span>
    </header>

    <section class="section">
      <h2 class="section-title">General</h2>
      <div class="row">
        <div>
          <span class="label">Notifications Enabled</span>
          <span class="sub">Show track pop-ups when songs change</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="enabled" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row">
        <div>
          <span class="label">Start with Windows</span>
          <span class="sub">Launch hidden in system tray on sign-in</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="autostart" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row">
        <div>
          <span class="label">Global Gaming Hotkeys</span>
          <span class="sub">Ctrl+Alt+Space (Play/Pause), Left/Right (Skip)</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="global_hotkeys" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row">
        <div>
          <span class="label">Music Source Filter</span>
          <span class="sub">Choose which players trigger pop-ups</span>
        </div>
        <select id="source_filter">
          <option value="youtube_music">YouTube Music &amp; Browsers</option>
          <option value="pwa_only">Player / PWA Only</option>
          <option value="all">All Media Players</option>
        </select>
      </div>
    </section>

    <section class="section">
      <h2 class="section-title">Overlay Appearance</h2>
      <div class="row">
        <div>
          <span class="label">Notification Style</span>
          <span class="sub">Overlay stays visible over fullscreen games</span>
        </div>
        <select id="notification_mode">
          <option value="overlay">Fullscreen Overlay (Gaming)</option>
          <option value="auto">Auto (Overlay in Fullscreen)</option>
          <option value="toast">Native Windows Toast</option>
        </select>
      </div>
      <div class="row">
        <div>
          <span class="label">Layout Preset</span>
          <span class="sub">Choose HUD size and detail density</span>
        </div>
        <select id="overlay_layout">
          <option value="card">Card (Default)</option>
          <option value="compact">Compact Pill (Gaming HUD)</option>
          <option value="expanded">Expanded Vinyl (With Album)</option>
        </select>
      </div>
      <div class="row">
        <div>
          <span class="label">Overlay Theme</span>
          <span class="sub">Frosted screen blend, album tint, or classic dark</span>
        </div>
        <select id="overlay_theme">
          <option value="adaptive_blend">Adaptive Blend (Color + Screen)</option>
          <option value="album_color">Album Color Only</option>
          <option value="dark">Classic Dark</option>
        </select>
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Corner Position</span>
        </div>
        <div class="corner-grid" id="cornerGrid">
          <button type="button" class="corner-btn" data-pos="top_left">Top Left</button>
          <button type="button" class="corner-btn" data-pos="top_right">Top Right</button>
          <button type="button" class="corner-btn" data-pos="bottom_left">Bottom Left</button>
          <button type="button" class="corner-btn" data-pos="bottom_right">Bottom Right</button>
        </div>
      </div>
      <div class="row">
        <div>
          <span class="label">Spinning Cover Wheel</span>
          <span class="sub">Rotate album artwork like a vinyl disc</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="spin_cover" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row">
        <div>
          <span class="label">Beat Visualizer</span>
          <span class="sub">Animated equalizer bars synced to playing audio</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="show_beats" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row">
        <div>
          <span class="label">Slide Animation</span>
          <span class="sub">Glide smoothly from the nearest screen edge</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="slide_animation" />
          <span class="slider"></span>
        </label>
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Display Duration</span>
          <span id="durationVal" class="value-pill">4.0s</span>
        </div>
        <input type="range" id="overlay_duration_ms" min="2000" max="10000" step="500" />
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Overlay Opacity</span>
          <span id="opacityVal" class="value-pill">88%</span>
        </div>
        <input type="range" id="overlay_opacity" min="0.60" max="1.00" step="0.02" />
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Notification Size</span>
          <span id="scaleVal" class="value-pill">100%</span>
        </div>
        <input type="range" id="overlay_scale" min="0.80" max="1.40" step="0.05" />
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Horizontal Offset (X)</span>
          <span id="marginXVal" class="value-pill">24px</span>
        </div>
        <input type="range" id="overlay_margin_x" min="0" max="200" step="4" />
      </div>
      <div class="row-col">
        <div class="row-head">
          <span class="label">Vertical Offset (Y)</span>
          <span id="marginYVal" class="value-pill">56px</span>
        </div>
        <input type="range" id="overlay_margin_y" min="0" max="200" step="4" />
      </div>
      <div class="row">
        <div>
          <span class="label">Silent Toast Audio</span>
          <span class="sub">Mute Windows chime when using Native Toast</span>
        </div>
        <label class="switch">
          <input type="checkbox" id="silent" />
          <span class="slider"></span>
        </label>
      </div>
    </section>
  </div>

  <footer>
    <button type="button" class="btn btn-secondary" id="resetBtn">Reset Defaults</button>
    <button type="button" class="btn btn-primary" id="previewBtn">Preview Popup</button>
  </footer>

<script>
  let saveTimer = null;

  function showSaved() {
    const el = document.getElementById("saveStatus");
    el.classList.add("visible");
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = setTimeout(() => el.classList.remove("visible"), 1400);
  }

  function applySettingsToForm(cfg) {
    if (!cfg) return;
    document.getElementById("enabled").checked = !!cfg.enabled;
    document.getElementById("autostart").checked = !!cfg.autostart;
    document.getElementById("global_hotkeys").checked = !!cfg.global_hotkeys;
    document.getElementById("spin_cover").checked = !!cfg.spin_cover;
    document.getElementById("show_beats").checked = !!cfg.show_beats;
    document.getElementById("slide_animation").checked = !!cfg.slide_animation;
    document.getElementById("silent").checked = !!cfg.silent;

    document.getElementById("source_filter").value = cfg.source_filter || "youtube_music";
    document.getElementById("notification_mode").value = cfg.notification_mode || "overlay";
    document.getElementById("overlay_layout").value = cfg.overlay_layout || "card";
    document.getElementById("overlay_theme").value = cfg.overlay_theme || "adaptive_blend";

    const dur = Number(cfg.overlay_duration_ms || 4000);
    document.getElementById("overlay_duration_ms").value = dur;
    document.getElementById("durationVal").textContent = (dur / 1000).toFixed(1) + "s";

    const op = Number(cfg.overlay_opacity ?? 0.88);
    document.getElementById("overlay_opacity").value = op.toFixed(2);
    document.getElementById("opacityVal").textContent = Math.round(op * 100) + "%";

    const sc = Number(cfg.overlay_scale ?? 1.0);
    document.getElementById("overlay_scale").value = sc.toFixed(2);
    document.getElementById("scaleVal").textContent = Math.round(sc * 100) + "%";

    const mx = Number(cfg.overlay_margin_x ?? 24);
    document.getElementById("overlay_margin_x").value = mx;
    document.getElementById("marginXVal").textContent = mx + "px";

    const my = Number(cfg.overlay_margin_y ?? 56);
    document.getElementById("overlay_margin_y").value = my;
    document.getElementById("marginYVal").textContent = my + "px";

    const pos = cfg.overlay_position || "bottom_right";
    document.querySelectorAll(".corner-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.pos === pos);
    });
  }

  async function loadSettings() {
    if (!window.pywebview || !window.pywebview.api) return;
    const cfg = await window.pywebview.api.get_settings();
    applySettingsToForm(cfg);
  }
  window.loadSettings = loadSettings;

  async function patchSetting(patch) {
    if (!window.pywebview || !window.pywebview.api) return;
    const cfg = await window.pywebview.api.update_settings(patch);
    applySettingsToForm(cfg);
    showSaved();
  }

  function bindEvents() {
    ["enabled", "autostart", "global_hotkeys", "spin_cover", "show_beats", "slide_animation", "silent"].forEach((id) => {
      document.getElementById(id).addEventListener("change", (e) => {
        patchSetting({ [id]: e.target.checked });
      });
    });

    ["source_filter", "notification_mode", "overlay_layout", "overlay_theme"].forEach((id) => {
      document.getElementById(id).addEventListener("change", (e) => {
        patchSetting({ [id]: e.target.value });
      });
    });

    document.querySelectorAll(".corner-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        patchSetting({ overlay_position: btn.dataset.pos });
      });
    });

    const durEl = document.getElementById("overlay_duration_ms");
    durEl.addEventListener("input", () => {
      document.getElementById("durationVal").textContent = (Number(durEl.value) / 1000).toFixed(1) + "s";
    });
    durEl.addEventListener("change", () => {
      patchSetting({ overlay_duration_ms: Number(durEl.value) });
    });

    const opEl = document.getElementById("overlay_opacity");
    opEl.addEventListener("input", () => {
      document.getElementById("opacityVal").textContent = Math.round(Number(opEl.value) * 100) + "%";
    });
    opEl.addEventListener("change", () => {
      patchSetting({ overlay_opacity: Number(opEl.value) });
    });

    const scEl = document.getElementById("overlay_scale");
    scEl.addEventListener("input", () => {
      document.getElementById("scaleVal").textContent = Math.round(Number(scEl.value) * 100) + "%";
    });
    scEl.addEventListener("change", () => {
      patchSetting({ overlay_scale: Number(scEl.value) });
    });

    const mxEl = document.getElementById("overlay_margin_x");
    mxEl.addEventListener("input", () => {
      document.getElementById("marginXVal").textContent = Number(mxEl.value) + "px";
    });
    mxEl.addEventListener("change", () => {
      patchSetting({ overlay_margin_x: Number(mxEl.value) });
    });

    const myEl = document.getElementById("overlay_margin_y");
    myEl.addEventListener("input", () => {
      document.getElementById("marginYVal").textContent = Number(myEl.value) + "px";
    });
    myEl.addEventListener("change", () => {
      patchSetting({ overlay_margin_y: Number(myEl.value) });
    });

    document.getElementById("previewBtn").addEventListener("click", async () => {
      if (window.pywebview && window.pywebview.api) {
        await window.pywebview.api.preview_popup();
      }
    });

    document.getElementById("resetBtn").addEventListener("click", async () => {
      if (window.pywebview && window.pywebview.api) {
        const cfg = await window.pywebview.api.reset_defaults();
        applySettingsToForm(cfg);
        showSaved();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    if (window.pywebview && window.pywebview.api) {
      loadSettings();
    } else {
      window.addEventListener("pywebviewready", loadSettings, { once: true });
    }
  });
</script>
</body>
</html>
"""


class SettingsAPI:
    """Python-to-JS bridge exposed to the Settings WebView2 window."""

    def __init__(
        self,
        config: AppConfig,
        on_config_changed: Callable[[], None],
        on_preview: Callable[[], None],
        on_hotkeys_toggled: Callable[[bool], None],
        on_source_filter_changed: Callable[[], None],
        config_path: Path | None = None,
        autostart_getter: Callable[[], bool] | None = None,
        autostart_setter: Callable[[bool], None] | None = None,
    ) -> None:
        self._config = config
        self._on_config_changed = on_config_changed
        self._on_preview = on_preview
        self._on_hotkeys_toggled = on_hotkeys_toggled
        self._on_source_filter_changed = on_source_filter_changed
        self._config_path = config_path
        self._get_autostart = autostart_getter or is_autostart_enabled
        self._set_autostart = autostart_setter or set_autostart

    def get_settings(self) -> dict[str, Any]:
        data = asdict(self._config.normalized())
        data["autostart"] = bool(self._get_autostart())
        return data

    def _apply_normalized(self, normalized: AppConfig) -> None:
        self._config.enabled = normalized.enabled
        self._config.source_filter = normalized.source_filter
        self._config.debounce_ms = normalized.debounce_ms
        self._config.silent = normalized.silent
        self._config.notification_mode = normalized.notification_mode
        self._config.overlay_position = normalized.overlay_position
        self._config.overlay_duration_ms = normalized.overlay_duration_ms
        self._config.overlay_theme = normalized.overlay_theme
        self._config.spin_cover = normalized.spin_cover
        self._config.global_hotkeys = normalized.global_hotkeys
        self._config.overlay_opacity = normalized.overlay_opacity
        self._config.overlay_scale = normalized.overlay_scale
        self._config.overlay_margin_x = normalized.overlay_margin_x
        self._config.overlay_margin_y = normalized.overlay_margin_y
        self._config.show_beats = normalized.show_beats
        self._config.overlay_layout = normalized.overlay_layout
        self._config.slide_animation = normalized.slide_animation

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            return self.get_settings()

        old_hotkeys = self._config.global_hotkeys
        old_filter = self._config.source_filter
        old_enabled = self._config.enabled

        candidate = AppConfig(
            enabled=patch.get("enabled", self._config.enabled),
            source_filter=patch.get("source_filter", self._config.source_filter),
            debounce_ms=patch.get("debounce_ms", self._config.debounce_ms),
            silent=patch.get("silent", self._config.silent),
            notification_mode=patch.get("notification_mode", self._config.notification_mode),
            overlay_position=patch.get("overlay_position", self._config.overlay_position),
            overlay_duration_ms=patch.get("overlay_duration_ms", self._config.overlay_duration_ms),
            overlay_theme=patch.get("overlay_theme", self._config.overlay_theme),
            spin_cover=patch.get("spin_cover", self._config.spin_cover),
            global_hotkeys=patch.get("global_hotkeys", self._config.global_hotkeys),
            overlay_opacity=patch.get("overlay_opacity", self._config.overlay_opacity),
            overlay_scale=patch.get("overlay_scale", self._config.overlay_scale),
            overlay_margin_x=patch.get("overlay_margin_x", self._config.overlay_margin_x),
            overlay_margin_y=patch.get("overlay_margin_y", self._config.overlay_margin_y),
            show_beats=patch.get("show_beats", self._config.show_beats),
            overlay_layout=patch.get("overlay_layout", self._config.overlay_layout),
            slide_animation=patch.get("slide_animation", self._config.slide_animation),
        ).normalized()

        self._apply_normalized(candidate)
        save_config(self._config, path=self._config_path)

        if "autostart" in patch:
            try:
                self._set_autostart(bool(patch["autostart"]))
            except Exception as exc:
                logger.exception("Failed to update autostart setting: %s", exc)

        if self._config.global_hotkeys != old_hotkeys:
            self._on_hotkeys_toggled(self._config.global_hotkeys)
        if self._config.source_filter != old_filter or self._config.enabled != old_enabled:
            self._on_source_filter_changed()
        self._on_config_changed()

        return self.get_settings()

    def preview_popup(self) -> bool:
        self._on_preview()
        return True

    def reset_defaults(self) -> dict[str, Any]:
        old_hotkeys = self._config.global_hotkeys
        old_filter = self._config.source_filter
        old_enabled = self._config.enabled

        defaults = AppConfig()
        self._apply_normalized(defaults)
        save_config(self._config, path=self._config_path)

        if self._config.global_hotkeys != old_hotkeys:
            self._on_hotkeys_toggled(self._config.global_hotkeys)
        if self._config.source_filter != old_filter or self._config.enabled != old_enabled:
            self._on_source_filter_changed()
        self._on_config_changed()

        return self.get_settings()


class SettingsWindow:
    """Dedicated hidden-on-close WebView2 settings window."""

    def __init__(self, api: SettingsAPI, start_visible: bool = False) -> None:
        self.api = api
        self._allow_close = False
        self._window = webview.create_window(
            title="PopUp Music — Settings",
            html=SETTINGS_HTML,
            js_api=self.api,
            width=560,
            height=700,
            min_size=(480, 560),
            hidden=not start_visible,
            background_color="#111216",
        )
        if self._window is not None:
            self._window.events.closing += self._on_closing
            self._window.events.shown += lambda: apply_window_icon(self._window)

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
            self._window.evaluate_js("window.loadSettings && window.loadSettings()")
        except Exception as exc:
            logger.debug("Could not show settings window: %s", exc)

    def hide(self) -> None:
        if self._window is None:
            return
        try:
            self._window.hide()
        except Exception as exc:
            logger.debug("Could not hide settings window: %s", exc)

    def close_permanently(self) -> None:
        self._allow_close = True
        if self._window is None:
            return
        try:
            self._window.destroy()
        except Exception as exc:
            logger.debug("Could not destroy settings window: %s", exc)
