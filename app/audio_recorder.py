"""Live microphone recording helper for Voxora Studio STT."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

__all__ = ["MicRecorder"]


class MicRecorder:
    """Capture mono 16 kHz microphone audio and save it as a WAV file."""

    def __init__(self, sample_rate: int = 16_000, channels: int = 1) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._started_at: float | None = None

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    @property
    def elapsed_seconds(self) -> float:
        if self._started_at is None:
            return 0.0
        return max(0.0, time.monotonic() - self._started_at)

    def _callback(self, indata, _frames, _time_info, status) -> None:
        if status:
            log.debug("Mikrofon akışı durumu: %s", status)
        chunk = np.asarray(indata, dtype=np.float32).copy()
        with self._lock:
            self._chunks.append(chunk)

    def start(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd

        with self._lock:
            self._chunks = []
        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            callback=self._callback,
        )
        stream.start()
        self._stream = stream
        self._started_at = time.monotonic()
        log.info("Mikrofon kaydı başlatıldı (%d Hz, %d kanal)", self.sample_rate, self.channels)

    def stop(self, output_dir: Path | str) -> Path:
        stream = self._stream
        self._stream = None
        self._started_at = None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

        with self._lock:
            chunks = self._chunks
            self._chunks = []

        if not chunks:
            raise RuntimeError("Mikrofondan ses verisi alınamadı.")

        audio = np.concatenate(chunks, axis=0)
        if audio.ndim > 1 and audio.shape[1] == 1:
            audio = audio.reshape(-1)

        import soundfile as sf

        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = target_dir / f"mic_{stamp}.wav"
        sf.write(str(target), audio, self.sample_rate, subtype="PCM_16")
        log.info("Mikrofon kaydı kaydedildi: %s", target)
        return target

    def abort(self) -> None:
        """Stop capturing without writing a file (used on window close)."""
        stream = self._stream
        self._stream = None
        self._started_at = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._chunks = []
