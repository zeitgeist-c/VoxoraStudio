from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from shutil import which

from file_utils import unique_path

log = logging.getLogger(__name__)


def _no_window_flags() -> int:
    """Windows'ta ffmpeg icin ayri bir terminal penceresi olusmasini engeller."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


@dataclass
class CompressionResult:
    ok: bool
    input_path: Path
    output_path: Path | None
    original_size: int
    compressed_size: int | None
    ratio: float | None
    duration_seconds: float | None
    codec: str
    bitrate: str
    error: str | None = None
    cancelled: bool = False


def _bundled_ffmpeg() -> str | None:
    from file_utils import bundled_bin

    return bundled_bin("ffmpeg.exe")


def _ffmpeg_path() -> str:
    bundled = _bundled_ffmpeg()
    if bundled:
        return bundled
    path = which("ffmpeg")
    if path:
        return path
    return "ffmpeg"


def ffmpeg_available() -> bool:
    try:
        result = subprocess.run(
            [_ffmpeg_path(), "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=_no_window_flags(),
        )
        return result.returncode == 0
    except Exception:
        return False


def _tail_error(stderr_text: str, returncode: int) -> str:
    lines = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip()]
    if lines:
        return "\n".join(lines[-4:])
    return f"FFmpeg çıkış kodu: {returncode}"


def compress_to_opus(
    input_path: str | Path,
    output_path: str | Path | None = None,
    bitrate: str = "48k",
    channels: int = 1,
    output_dir: str | Path | None = None,
    progress_callback: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> CompressionResult:
    input_path = Path(input_path)
    if not input_path.exists():
        return CompressionResult(
            ok=False,
            input_path=input_path,
            output_path=None,
            original_size=0,
            compressed_size=None,
            ratio=None,
            duration_seconds=None,
            codec="libopus",
            bitrate=bitrate,
            error=f"Girdi dosyası bulunamadı: {input_path}",
        )

    try:
        if output_path is None:
            target_dir = Path(output_dir) if output_dir else input_path.parent
            target_dir.mkdir(parents=True, exist_ok=True)
            output_path = unique_path(target_dir, f"{input_path.stem}.opus")

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if input_path.resolve() == output_path.resolve():
            output_path = unique_path(output_path.parent, output_path.name)
        original_size = input_path.stat().st_size
    except Exception as e:
        return CompressionResult(
            ok=False,
            input_path=input_path,
            output_path=None,
            original_size=0,
            compressed_size=None,
            ratio=None,
            duration_seconds=None,
            codec="libopus",
            bitrate=bitrate,
            error=str(e),
        )

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        return CompressionResult(
            ok=False,
            input_path=input_path,
            output_path=None,
            original_size=original_size,
            compressed_size=None,
            ratio=None,
            duration_seconds=None,
            codec="libopus",
            bitrate=bitrate,
            error="FFmpeg bulunamadı.",
        )

    from app import media_tools

    total_duration = media_tools.probe_duration(input_path)
    cmd = [
        ffmpeg,
        "-y",
        "-i", str(input_path),
        "-vn",
        "-c:a", "libopus",
        "-b:a", bitrate,
        "-vbr", "on",
        "-compression_level", "10",
        "-ac", str(channels),
        str(output_path),
    ]

    start = time.perf_counter()
    ok, err, cancelled = media_tools.run_ffmpeg_with_progress(
        cmd,
        total_duration=total_duration,
        timeout=300,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[output_path],
    )
    elapsed = time.perf_counter() - start

    if cancelled:
        return CompressionResult(
            ok=False,
            input_path=input_path,
            output_path=None,
            original_size=original_size,
            compressed_size=None,
            ratio=None,
            duration_seconds=elapsed,
            codec="libopus",
            bitrate=bitrate,
            error="İşlem iptal edildi.",
            cancelled=True,
        )

    if not ok or not output_path.is_file():
        return CompressionResult(
            ok=False,
            input_path=input_path,
            output_path=None,
            original_size=original_size,
            compressed_size=None,
            ratio=None,
            duration_seconds=elapsed,
            codec="libopus",
            bitrate=bitrate,
            error=err or "Sıkıştırma başarısız.",
        )

    compressed_size = output_path.stat().st_size
    ratio = compressed_size / original_size if original_size > 0 else 0

    return CompressionResult(
        ok=True,
        input_path=input_path,
        output_path=output_path,
        original_size=original_size,
        compressed_size=compressed_size,
        ratio=ratio,
        duration_seconds=elapsed,
        codec="libopus",
        bitrate=bitrate,
    )
