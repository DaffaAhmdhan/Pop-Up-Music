from __future__ import annotations

import logging
import math
import time

logger = logging.getLogger(__name__)


def compute_beat_bars(
    peak: float,
    phase: float,
    prev_bars: list[float] | None = None,
    num_bars: int = 5,
) -> list[float]:
    """Computes smooth, bounded equalizer bar levels [0.12, 1.0] from an audio peak."""
    count = max(1, int(num_bars))
    clamped_peak = max(0.0, min(1.0, float(peak)))
    # Non-linear curve keeps moderate music lively while preserving punchy beat peaks.
    energy = clamped_peak ** 0.72 if clamped_peak > 0.0 else 0.0

    # Center-weighted profile for bass/beat emphasis on inner bars.
    center = (count - 1) / 2.0
    bars: list[float] = []
    for idx in range(count):
        dist = abs(idx - center) / max(1.0, center)
        band_weight = 1.0 - 0.28 * dist
        wave = 0.64 + 0.36 * abs(math.sin(phase * (3.2 + idx * 0.95) + idx * 1.15))
        target = 0.12 + 0.88 * min(1.0, energy * band_weight * wave * 1.18)

        if prev_bars is not None and idx < len(prev_bars):
            prev = max(0.12, min(1.0, float(prev_bars[idx])))
            alpha = 0.68 if target >= prev else 0.38
            val = prev + (target - prev) * alpha
        else:
            val = target

        bars.append(round(max(0.12, min(1.0, val)), 4))

    return bars


class AudioBeatMeter:
    """Reads live Windows speaker output peaks via WASAPI with synthetic fallback."""

    def __init__(self, num_bars: int = 5) -> None:
        self._num_bars = max(1, int(num_bars))
        self._meter = None
        self._com_initialized = False
        self._init_attempted_at = 0.0
        self._bars: list[float] = [0.18] * self._num_bars
        self._beat_energy = 0.0

    @property
    def beat_energy(self) -> float:
        return self._beat_energy

    def _ensure_meter(self) -> None:
        if self._meter is not None:
            return
        now = time.monotonic()
        if (now - self._init_attempted_at) < 2.0:
            return
        self._init_attempted_at = now

        try:
            import comtypes
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

            if not self._com_initialized:
                try:
                    comtypes.CoInitialize()
                    self._com_initialized = True
                except OSError:
                    # COM already initialized on this thread in another mode.
                    pass

            speakers = AudioUtilities.GetSpeakers()
            device = getattr(speakers, "_dev", speakers)
            iface = device.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
            self._meter = iface.QueryInterface(IAudioMeterInformation)
        except Exception as exc:
            logger.debug("WASAPI audio meter unavailable, using fallback wave: %s", exc)
            self._meter = None

    def _read_peak(self, phase: float) -> float:
        self._ensure_meter()
        if self._meter is not None:
            try:
                peak = float(self._meter.GetPeakValue())
                return max(0.0, min(1.0, peak))
            except Exception as exc:
                logger.debug("Audio meter read failed, resetting: %s", exc)
                self._meter = None

        # Rhythmic synthetic fallback when no WASAPI endpoint is accessible.
        pulse = 0.5 + 0.5 * math.sin(phase * 4.0)
        return 0.25 + 0.45 * (pulse**2)

    def sample(self, elapsed: float | None = None) -> list[float]:
        phase = time.monotonic() if elapsed is None else float(elapsed)
        peak = self._read_peak(phase)
        self._bars = compute_beat_bars(
            peak=peak,
            phase=phase,
            prev_bars=self._bars,
            num_bars=self._num_bars,
        )
        self._beat_energy = max(self._bars) if self._bars else 0.0
        return list(self._bars)

    def close(self) -> None:
        self._meter = None
        if self._com_initialized:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass
            self._com_initialized = False
