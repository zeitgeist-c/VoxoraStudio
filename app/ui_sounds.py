"""Soft, pleasant in-memory UI chime synthesizer for Voxora Studio.

Replaces harsh Windows system ``MessageBeep`` alerts with gentle marimba-like
two-note chimes played asynchronously via ``winsound.PlaySound(SND_MEMORY)``.
Zero external audio files required.
"""
from __future__ import annotations

import io
import logging
import os
import sys
import wave
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

__all__ = ["play_ui_sound"]

_SAMPLE_RATE = 44_100


def _synth_note(freq_hz: float, duration_s: float, amplitude: float) -> np.ndarray:
    n = max(1, int(_SAMPLE_RATE * duration_s))
    t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float32)
    # Warm sine + subtle 2nd harmonic for a soft bell/marimba feel
    wave_sig = (
        0.84 * np.sin(2.0 * np.pi * freq_hz * t)
        + 0.16 * np.sin(2.0 * np.pi * (freq_hz * 2.0) * t)
    )
    # Smooth 8 ms fade-in + natural exponential decay
    attack_n = min(n, int(_SAMPLE_RATE * 0.008))
    env = np.exp(-5.2 * (t / max(duration_s, 1e-4)))
    if attack_n > 1:
        env[:attack_n] *= np.linspace(0.0, 1.0, attack_n, dtype=np.float32)
    return (wave_sig * env * amplitude).astype(np.float32)


@lru_cache(maxsize=4)
def _build_chime_wav(kind: str) -> bytes:
    """Build and cache a gentle 16-bit mono PCM WAV byte buffer."""
    if kind == "save":
        # Warm ascending C5 -> G5 confirmation chime
        n1 = _synth_note(523.25, 0.13, 0.16)
        n2 = _synth_note(783.99, 0.22, 0.14)
        offset = int(_SAMPLE_RATE * 0.075)
    else:
        # Calm descending G5 -> E5 minimize-to-tray chime
        n1 = _synth_note(783.99, 0.12, 0.13)
        n2 = _synth_note(659.25, 0.20, 0.12)
        offset = int(_SAMPLE_RATE * 0.070)

    total = max(n1.size, offset + n2.size)
    mix = np.zeros(total, dtype=np.float32)
    mix[: n1.size] += n1
    mix[offset : offset + n2.size] += n2
    pcm = np.clip(mix * 32767.0, -32768.0, 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def play_ui_sound(kind: str = "save") -> bool:
    """Play a gentle UI sound asynchronously on Windows; skip cleanly in headless/offscreen mode."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    if sys.platform != "win32":
        return False
    try:
        import winsound

        wav_bytes = _build_chime_wav("save" if kind == "save" else "tray")
        winsound.PlaySound(
            wav_bytes,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        return True
    except Exception:
        log.debug("UI chime çalınamadı (%s)", kind, exc_info=True)
        return False
