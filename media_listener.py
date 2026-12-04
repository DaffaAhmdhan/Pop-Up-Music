from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Callable

from PIL import Image
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSession as SMTCPSession,
    GlobalSystemMediaTransportControlsSessionManager as GSMTC,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

logger = logging.getLogger(__name__)

COVER_CACHE_DIR = Path(tempfile.gettempdir()) / "PopUpMusicCovers"
MAX_CACHED_COVERS = 20

PWA_PATTERNS = (
    "youtube",
    "music.youtube",
    "ytmdesktop",
    "th-ch",
    "crx_",
    "python",
    "pythonw",
    "msedgewebview2",
    "popupmusic",
)

BROWSER_PATTERNS = (
    "chrome",
    "msedge",
    "brave",
    "firefox",
    "opera",
    "vivaldi",
    "arc",
)


@dataclass(frozen=True)
class TrackInfo:
    title: str
    artist: str
    album: str
    source_app: str
    cover_path: str | None
    cover_hash: str | None
    position_s: float = 0.0
    duration_s: float = 0.0


def matches_source_filter(source_app_id: str, mode: str) -> bool:
    if mode == "all":
        return True
    normalized = (source_app_id or "").lower()
    if any(pat in normalized for pat in PWA_PATTERNS):
        return True
    if mode == "pwa_only":
        return False
    # Default "youtube_music" also allows common desktop browsers where YTM runs.
    return any(pat in normalized for pat in BROWSER_PATTERNS)


def save_cover_image(
    raw_bytes: bytes,
    cache_dir: Path | None = None,
    max_files: int = MAX_CACHED_COVERS,
) -> tuple[str | None, str | None]:
    if not raw_bytes:
        return None, None

    target_dir = cache_dir or COVER_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    cover_hash = hashlib.sha1(raw_bytes).hexdigest()[:12]
    out_path = target_dir / f"cover_{cover_hash}.png"

    if out_path.exists():
        try:
            os.utime(out_path, None)
        except OSError:
            pass
    else:
        try:
            with Image.open(BytesIO(raw_bytes)) as img:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                img.save(out_path, format="PNG")
        except Exception as exc:
            logger.warning("Failed to decode thumbnail image: %s", exc)
            return None, None

    _prune_cover_cache(target_dir, max_files=max_files)
    return str(out_path), cover_hash


def _prune_cover_cache(cache_dir: Path, max_files: int = MAX_CACHED_COVERS) -> None:
    try:
        files = [p for p in cache_dir.iterdir() if p.is_file() and p.name.startswith("cover_")]
        if len(files) <= max_files:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for old_file in files[: len(files) - max_files]:
            try:
                old_file.unlink()
            except OSError:
                pass
    except OSError:
        pass


class TrackDeduplicator:
    """Prevents duplicate notifications while allowing delayed album art updates."""

    def __init__(self, cover_grace_seconds: float = 5.0) -> None:
        self._cover_grace_seconds = cover_grace_seconds
        self._last_key: tuple[str, str] | None = None
        self._last_had_cover = False
        self._last_emit_time = 0.0

    def should_emit(self, track: TrackInfo, now: float | None = None) -> bool:
        timestamp = time.monotonic() if now is None else now
        key = (track.title.strip(), track.artist.strip())
        has_cover = track.cover_path is not None

        if key != self._last_key:
            self._last_key = key
            self._last_had_cover = has_cover
            self._last_emit_time = timestamp
            return True

        if (
            not self._last_had_cover
            and has_cover
            and (timestamp - self._last_emit_time) <= self._cover_grace_seconds
        ):
            self._last_had_cover = True
            self._last_emit_time = timestamp
            return True

        return False

    def reset(self) -> None:
        self._last_key = None
        self._last_had_cover = False
        self._last_emit_time = 0.0


async def _read_thumbnail_bytes(thumbnail_ref) -> bytes | None:
    if thumbnail_ref is None:
        return None
    stream = None
    try:
        stream = await thumbnail_ref.open_read_async()
        size = int(getattr(stream, "size", 0) or 0)
        if size <= 0:
            size = 1024 * 1024  # Fallback 1MB cap if stream reports 0
        buf = Buffer(size)
        result_buf = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        data = bytes(result_buf)
        return data if data else None
    except Exception as exc:
        logger.debug("Could not read SMTC thumbnail: %s", exc)
        return None
    finally:
        if stream is not None and hasattr(stream, "close"):
            try:
                stream.close()
            except Exception:
                pass


async def _extract_track_from_session(
    session: SMTCPSession,
    require_playing: bool = True,
) -> tuple[TrackInfo | None, str]:
    playback_info = session.get_playback_info()
    status = playback_info.playback_status if playback_info else None
    status_name = status.name if status is not None else "UNKNOWN"

    if require_playing and status != PlaybackStatus.PLAYING:
        return None, status_name

    info = await session.try_get_media_properties_async()
    if info is None:
        return None, status_name

    title = (info.title or "").strip()
    if not title:
        return None, status_name

    artist = (info.artist or "").strip()
    album = (info.album_title or "").strip()
    source_app = session.source_app_user_model_id or ""

    cover_path: str | None = None
    cover_hash: str | None = None
    raw_thumb = await _read_thumbnail_bytes(info.thumbnail)
    if raw_thumb:
        cover_path, cover_hash = save_cover_image(raw_thumb)

    position_s = 0.0
    duration_s = 0.0
    try:
        timeline = session.get_timeline_properties()
        if timeline is not None:
            pos = getattr(timeline, "position", None)
            end = getattr(timeline, "end_time", None)
            if pos is not None:
                position_s = max(
                    0.0,
                    pos.total_seconds()
                    if hasattr(pos, "total_seconds")
                    else getattr(pos, "duration", 0) / 1e7,
                )
            if end is not None:
                duration_s = max(
                    0.0,
                    end.total_seconds()
                    if hasattr(end, "total_seconds")
                    else getattr(end, "duration", 0) / 1e7,
                )
    except Exception:
        pass

    return (
        TrackInfo(
            title=title,
            artist=artist,
            album=album,
            source_app=source_app,
            cover_path=cover_path,
            cover_hash=cover_hash,
            position_s=position_s,
            duration_s=duration_s,
        ),
        status_name,
    )


def _select_candidate_sessions(
    manager: GSMTC,
    source_filter: str,
) -> list[SMTCPSession]:
    candidates: list[SMTCPSession] = []
    seen_ids: set[str] = set()

    current = manager.get_current_session()
    if current is not None:
        app_id = current.source_app_user_model_id or ""
        if matches_source_filter(app_id, source_filter):
            candidates.append(current)
            seen_ids.add(app_id)

    for session in manager.get_sessions():
        app_id = session.source_app_user_model_id or ""
        if app_id in seen_ids:
            continue
        if matches_source_filter(app_id, source_filter):
            candidates.append(session)
            seen_ids.add(app_id)

    return candidates


async def get_current_track(source_filter: str = "youtube_music") -> TrackInfo | None:
    manager = await GSMTC.request_async()
    for session in _select_candidate_sessions(manager, source_filter):
        try:
            track, _ = await _extract_track_from_session(session, require_playing=True)
            if track is not None:
                return track
        except Exception as exc:
            logger.debug("Error reading session %s: %s", session.source_app_user_model_id, exc)
    return None


async def list_active_sessions() -> list[dict[str, str]]:
    manager = await GSMTC.request_async()
    sessions = list(manager.get_sessions())
    current = manager.get_current_session()
    current_id = current.source_app_user_model_id if current else None

    results: list[dict[str, str]] = []
    for session in sessions:
        app_id = session.source_app_user_model_id or ""
        playback_info = session.get_playback_info()
        status = playback_info.playback_status.name if playback_info else "UNKNOWN"
        title = ""
        artist = ""
        try:
            props = await session.try_get_media_properties_async()
            if props is not None:
                title = (props.title or "").strip()
                artist = (props.artist or "").strip()
        except Exception as exc:
            logger.debug("Failed to read properties for %s: %s", app_id, exc)

        results.append(
            {
                "source_app_user_model_id": app_id,
                "is_current": str(app_id == current_id),
                "status": status,
                "title": title,
                "artist": artist,
            }
        )
    return results


class MediaListener:
    """Async Windows SMTC listener with debouncing and track deduplication."""

    def __init__(
        self,
        get_source_filter: Callable[[], str],
        get_debounce_ms: Callable[[], int],
        is_enabled: Callable[[], bool],
        on_track_changed: Callable[[TrackInfo], None],
        on_state_changed: Callable[[TrackInfo | None], None] | None = None,
    ) -> None:
        self._get_source_filter = get_source_filter
        self._get_debounce_ms = get_debounce_ms
        self._is_enabled = is_enabled
        self._on_track_changed = on_track_changed
        self._on_state_changed = on_state_changed

        self._dedup = TrackDeduplicator()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._debounce_handle: asyncio.TimerHandle | None = None

        self._manager: GSMTC | None = None
        self._manager_tokens: list[tuple[str, object]] = []
        self._session_subs: list[tuple[SMTCPSession, object, object]] = []
        self._last_active_key: tuple[str, str, str, str, str | None] | None = None

    def reset_deduplication(self) -> None:
        self._dedup.reset()

    def trigger_refresh(self) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._schedule_check)

    def stop(self) -> None:
        if self._loop and not self._loop.is_closed() and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._manager = await GSMTC.request_async()

        def _on_sessions_changed(_sender, _args) -> None:
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._on_manager_sessions_changed)

        tok_curr = self._manager.add_current_session_changed(_on_sessions_changed)
        tok_sess = self._manager.add_sessions_changed(_on_sessions_changed)
        self._manager_tokens = [("current", tok_curr), ("sessions", tok_sess)]

        self._rebind_session_handlers()
        await self._check_now()

        try:
            while not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    await self._check_now()
        finally:
            self._cleanup()

    def _on_manager_sessions_changed(self) -> None:
        self._rebind_session_handlers()
        self._schedule_check()

    def _rebind_session_handlers(self) -> None:
        self._clear_session_handlers()
        if self._manager is None:
            return

        def _on_session_event(_sender, _args) -> None:
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._schedule_check)

        for session in self._manager.get_sessions():
            try:
                tok_media = session.add_media_properties_changed(_on_session_event)
                tok_play = session.add_playback_info_changed(_on_session_event)
                self._session_subs.append((session, tok_media, tok_play))
            except Exception as exc:
                logger.debug("Failed to subscribe to session events: %s", exc)

    def _clear_session_handlers(self) -> None:
        for session, tok_media, tok_play in self._session_subs:
            try:
                session.remove_media_properties_changed(tok_media)
            except Exception:
                pass
            try:
                session.remove_playback_info_changed(tok_play)
            except Exception:
                pass
        self._session_subs.clear()

    def _schedule_check(self) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        if self._debounce_handle is not None:
            self._debounce_handle.cancel()
        delay_sec = max(0.0, self._get_debounce_ms() / 1000.0)
        self._debounce_handle = self._loop.call_later(
            delay_sec, lambda: asyncio.create_task(self._check_now())
        )

    async def _check_now(self) -> None:
        try:
            source_filter = self._get_source_filter()
            track = await get_current_track(source_filter)
        except Exception as exc:
            logger.exception("Error checking SMTC sessions: %s", exc)
            return

        active_key = (
            (track.title, track.artist, track.album, track.source_app, track.cover_hash)
            if track is not None
            else None
        )
        if active_key != self._last_active_key:
            self._last_active_key = active_key
            if self._on_state_changed is not None:
                try:
                    self._on_state_changed(track)
                except Exception as exc:
                    logger.debug("on_state_changed callback error: %s", exc)

        if track is None:
            return

        if not self._is_enabled():
            return

        if self._dedup.should_emit(track):
            try:
                self._on_track_changed(track)
            except Exception as exc:
                logger.exception("on_track_changed callback error: %s", exc)

    def _cleanup(self) -> None:
        if self._debounce_handle is not None:
            self._debounce_handle.cancel()
            self._debounce_handle = None
        self._clear_session_handlers()
        if self._manager is not None:
            for kind, tok in self._manager_tokens:
                try:
                    if kind == "current":
                        self._manager.remove_current_session_changed(tok)
                    else:
                        self._manager.remove_sessions_changed(tok)
                except Exception:
                    pass
            self._manager_tokens.clear()
