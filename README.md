# PopUp Music

Self-contained Windows background YouTube Music player with a fullscreen gaming overlay (adaptive color-blending + spinning vinyl cover wheel) and global hotkeys.

## Features
- **Built-in YouTube Music Player**: Opens `https://music.youtube.com` inside a dedicated Edge WebView2 window with persistent login (`%APPDATA%\PopUpMusic\webview_profile`). Closing (`X`) hides it to the system tray so music keeps playing in the background.
- **Fullscreen & Gaming Overlay**: Click-through, non-activating topmost pop-up (`WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOPMOST`) that appears over fullscreen apps and Borderless Windowed games without stealing focus or injecting into games.
- **Adaptive Blending, Spinning Wheel & Beat Visualizer**: True per-pixel RGBA frosted glass with soft drop shadows, smooth slide-in/out animation, accent color extracted from album art, spinning vinyl cover, marquee scrolling for long titles, and 5 audio-reactive equalizer bars synced to Windows speaker output.
- **Layout Presets**: Choose between **Card (Default)**, **Compact Pill (Gaming HUD)**, and **Expanded Vinyl (With Album)** inside **Settings → Notification Settings...**.
- **Global Gaming Hotkeys**: Control playback without leaving your game:
  - `Ctrl + Alt + Space`: Play / Pause
  - `Ctrl + Alt + Right`: Next Track
  - `Ctrl + Alt + Left`: Previous Track

> **Gaming Display Mode Note:** The overlay appears over all **Borderless Windowed** games and fullscreen apps (browser fullscreen, YouTube fullscreen, VLC, Discord, modern DX12/Vulkan games). If an older game uses **Exclusive Fullscreen**, switch that game's display setting to **Borderless Windowed** so Windows can composite the overlay on top.

## Quick Start

1. **Open the PopUp Music Player**:
   Double-click the **PopUp Music** icon on your Desktop (or run `.venv\Scripts\pythonw.exe main.py`). Closing the window hides it to the system tray while music keeps playing. Double-clicking the Desktop icon again brings the player back to the front.

2. **Start silently in the background (tray only)**:
   Double-click `start_background.vbs` (or run `.venv\Scripts\pythonw.exe main.py --start-hidden --notify-ready`).

3. **Diagnostics from PowerShell:**
   - Test the fullscreen/gaming overlay:
     ```powershell
     .\.venv\Scripts\python.exe main.py --test-overlay
     ```
   - Open the Settings window:
     ```powershell
     .\.venv\Scripts\python.exe main.py --settings
     ```
   - Test the native Windows Toast notification:
     ```powershell
     .\.venv\Scripts\python.exe main.py --test-toast
     ```
   - List active media players detected by Windows:
     ```powershell
     .\.venv\Scripts\python.exe main.py --list-sessions
     ```

## System Tray Menu
Right-click the tray icon (or click **Open Music Player**) to:
- **Open Music Player**: Show or restore the built-in YouTube Music player window.
- **Settings...**: Open the dedicated Settings window (live preview, corner picker, opacity, duration, theme, spinning wheel, hotkeys, and startup toggle).
- **Play / Pause**, **Next Track**, **Previous Track**: Control playback directly from the tray.
- **Notifications Enabled**: Pause or resume pop-up notifications.
- **Notification Style**: *Fullscreen Overlay (Gaming)*, *Auto (Overlay in Fullscreen)*, or *Native Windows Toast*.
- **Overlay Theme**: *Adaptive Blend (Color + Screen)*, *Album Color Only*, or *Classic Dark*.
- **Overlay Position**: *Bottom Right*, *Top Right*, *Top Left*, or *Bottom Left*.
- **Spinning Cover Wheel**: Toggle rotating vinyl-disc album art.
- **Beat Visualizer**: Toggle the 5-bar audio-reactive beat equalizer.
- **Global Hotkeys (`Ctrl+Alt+Space/←/→`)**: Toggle global gaming hotkeys.
- **Source Filter**: *YouTube Music & Browsers*, *YouTube Music PWA / App Only*, or *All Media Players*.
- **Show Now Playing**: Manually pop up the current track.
- **Start with Windows**: Automatically start hidden in the tray on Windows sign-in.
- **Quit**: Exit the player and background notifier completely.
