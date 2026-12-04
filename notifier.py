from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from windows_toasts import (
    AudioSource,
    Toast,
    ToastAudio,
    ToastDisplayImage,
    ToastImagePosition,
    WindowsToaster,
)

from overlay import OverlayNotifier, is_fullscreen_app_active

if TYPE_CHECKING:
    from media_listener import TrackInfo

logger = logging.getLogger(__name__)

TOAST_TAG = "now-playing"
TOAST_GROUP = "pop-up-music"


class MusicNotifier:
    """Shows silent Windows notifications via fullscreen overlay or Windows Toast."""

    def __init__(self, app_name: str = "PopUp Music") -> None:
        self._toaster = WindowsToaster(app_name)
        self._overlay: OverlayNotifier | None = None
        self._overlay_lock = threading.Lock()

    def _get_overlay(self) -> OverlayNotifier:
        with self._overlay_lock:
            if self._overlay is None:
                self._overlay = OverlayNotifier()
            return self._overlay

    @staticmethod
    def _should_use_overlay(mode: str) -> bool:
        if mode == "overlay":
            return True
        if mode == "auto":
            return is_fullscreen_app_active()
        return False

    def show_track(
        self,
        track: TrackInfo,
        silent: bool = True,
        mode: str = "overlay",
        position: str = "bottom_right",
        duration_ms: int = 4000,
        theme: str = "adaptive_blend",
        spin_cover: bool = True,
        opacity: float = 0.88,
        scale: float = 1.0,
        margin_x: int = 24,
        margin_y: int = 56,
        show_beats: bool = True,
        layout: str = "card",
        slide_animation: bool = True,
    ) -> None:
        title = track.title.strip() or "Unknown Track"
        artist = track.artist.strip() or "Unknown Artist"

        if self._should_use_overlay(mode):
            self._get_overlay().show(
                title=title,
                artist=artist,
                cover_path=track.cover_path,
                position=position,
                duration_ms=duration_ms,
                label="NOW PLAYING",
                theme=theme,
                spin_cover=spin_cover,
                opacity=opacity,
                scale=scale,
                margin_x=margin_x,
                margin_y=margin_y,
                show_beats=show_beats,
                layout=layout,
                album=track.album,
                slide_animation=slide_animation,
            )
            return

        self._show_toast(
            title=title,
            subtitle=artist,
            image_path=track.cover_path,
            silent=silent,
        )

    def show_status(
        self,
        title: str,
        message: str,
        silent: bool = True,
        mode: str = "overlay",
        position: str = "bottom_right",
        duration_ms: int = 3000,
        theme: str = "adaptive_blend",
        spin_cover: bool = False,
        opacity: float = 0.88,
        scale: float = 1.0,
        margin_x: int = 24,
        margin_y: int = 56,
        show_beats: bool = False,
        layout: str = "card",
        slide_animation: bool = True,
    ) -> None:
        if self._should_use_overlay(mode):
            self._get_overlay().show(
                title=title,
                artist=message,
                cover_path=None,
                position=position,
                duration_ms=duration_ms,
                label="STATUS",
                theme=theme,
                spin_cover=spin_cover,
                opacity=opacity,
                scale=scale,
                margin_x=margin_x,
                margin_y=margin_y,
                show_beats=show_beats,
                layout=layout,
                slide_animation=slide_animation,
            )
            return

        self._show_toast(title=title, subtitle=message, image_path=None, silent=silent)

    def _show_toast(
        self,
        title: str,
        subtitle: str,
        image_path: str | None,
        silent: bool,
    ) -> None:
        images: list[ToastDisplayImage] = []
        if image_path and Path(image_path).is_file():
            try:
                images.append(
                    ToastDisplayImage.fromPath(
                        image_path,
                        altText=title,
                        position=ToastImagePosition.AppLogo,
                    )
                )
            except Exception as exc:
                logger.warning("Failed to attach cover image %s: %s", image_path, exc)

        toast = Toast(
            text_fields=[title, subtitle],
            images=images,
            audio=ToastAudio(AudioSource.Default, silent=silent),
            tag=TOAST_TAG,
            group=TOAST_GROUP,
        )

        try:
            self._toaster.clear_toasts()
        except Exception as exc:
            logger.debug("clear_toasts failed (non-fatal): %s", exc)

        self._toaster.show_toast(toast)

    def close(self) -> None:
        with self._overlay_lock:
            if self._overlay is not None:
                self._overlay.close()
                self._overlay = None
