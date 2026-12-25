"""Offline FFmpeg-powered audio & video studio tools for Voxora Studio.

All operations reuse the bundled ``ffmpeg.exe`` / ``ffprobe.exe`` (or PATH
fallback) without any extra Python dependencies or network calls.
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from shutil import which

from app.job_progress import eta_from_fraction, parse_ffmpeg_progress_line, parse_ffmpeg_speed
from app.operations import ProgressThrottle, discard
from audio_compressor import _ffmpeg_path, _no_window_flags, ffmpeg_available
from file_utils import bundled_bin, unique_path

log = logging.getLogger(__name__)

__all__ = [
    "AUDIO_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "SUBTITLE_EXTENSIONS",
    "FORMAT_SPECS",
    "MediaToolResult",
    "ffprobe_path",
    "probe_duration",
    "has_audio_stream",
    "ffmpeg_available",
    "format_spec",
    "format_sample_rate_label",
    "run_ffmpeg_with_progress",
    "extract_audio_from_video",
    "convert_audio_format",
    "trim_audio",
    "split_audio_segments",
    "merge_audio_files",
    "enhance_audio",
    "mux_video_media",
    "change_audio_tempo",
]

AUDIO_EXTENSIONS = (".wav", ".mp3", ".opus", ".ogg", ".flac", ".m4a", ".aac", ".wma")
VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts")
SUBTITLE_EXTENSIONS = (".srt", ".vtt")

_VALID_AUDIO_FMTS = {"wav", "mp3", "opus", "flac", "m4a"}

# Per-format codec capabilities and smart UI defaults.
FORMAT_SPECS: dict[str, dict] = {
    "mp3": {
        "lossless": False,
        "sample_rates": (16000, 44100, 48000),
        "default_sr": 44100,
        "default_channels": 2,
        "bitrates": ("64k", "96k", "128k", "192k", "256k", "320k"),
        "default_bitrate": "192k",
    },
    "wav": {
        "lossless": True,
        "sample_rates": (16000, 44100, 48000),
        "default_sr": 48000,
        "default_channels": 2,
        "bitrates": (),
        "default_bitrate": "",
    },
    "opus": {
        "lossless": False,
        "sample_rates": (8000, 12000, 16000, 24000, 48000),
        "default_sr": 48000,
        "default_channels": 1,
        "bitrates": ("32k", "48k", "64k", "96k", "128k", "192k"),
        "default_bitrate": "64k",
    },
    "flac": {
        "lossless": True,
        "sample_rates": (16000, 44100, 48000),
        "default_sr": 48000,
        "default_channels": 2,
        "bitrates": (),
        "default_bitrate": "",
    },
    "m4a": {
        "lossless": False,
        "sample_rates": (16000, 44100, 48000),
        "default_sr": 44100,
        "default_channels": 2,
        "bitrates": ("64k", "96k", "128k", "192k", "256k", "320k"),
        "default_bitrate": "192k",
    },
}

ProgressCallback = Callable[[dict], None]
StopCheck = Callable[[], bool]


def format_spec(fmt: str | None) -> dict:
    cleaned = _normalize_format(fmt, "mp3")
    return FORMAT_SPECS[cleaned]


def format_sample_rate_label(sample_rate: int) -> str:
    sr = int(sample_rate)
    if sr == 44100:
        return "44.1 kHz"
    if sr % 1000 == 0:
        return f"{sr // 1000} kHz"
    return f"{sr / 1000:.1f} kHz"


def _snap_sample_rate(fmt: str, sample_rate: int) -> int:
    spec = format_spec(fmt)
    allowed = spec["sample_rates"]
    sr = int(sample_rate)
    if sr in allowed:
        return sr
    # libopus does not support 44.1 kHz natively; snap to 48 kHz instead of misreporting.
    if fmt == "opus" and sr == 44100:
        return 48000
    return min(allowed, key=lambda candidate: abs(candidate - sr))


@dataclass
class MediaToolResult:
    """Outcome record for any studio media tool execution."""

    ok: bool
    tool: str
    input_paths: list[Path]
    output_path: Path | None = None
    output_paths: list[Path] = field(default_factory=list)
    original_size: int = 0
    output_size: int = 0
    duration_seconds: float = 0.0
    summary: str = ""
    error: str | None = None
    cancelled: bool = False


def ffprobe_path() -> str:
    bundled = bundled_bin("ffprobe.exe")
    if bundled:
        return bundled
    found = which("ffprobe")
    return found or "ffprobe"


def probe_duration(path: str | Path) -> float:
    """Return media duration in seconds using ffprobe (0.0 if unavailable)."""
    target = Path(path)
    if not target.is_file():
        return 0.0
    cmd = [
        ffprobe_path(),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(target),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_no_window_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            value = float(proc.stdout.strip())
            return value if value >= 0 else 0.0
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return 0.0


def has_audio_stream(path: str | Path) -> bool:
    """Return True if the media file contains at least one audio stream."""
    target = Path(path)
    if not target.is_file():
        return False
    cmd = [
        ffprobe_path(),
        "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_type",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(target),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_no_window_flags(),
        )
        return proc.returncode == 0 and "audio" in (proc.stdout or "").lower()
    except (OSError, subprocess.SubprocessError):
        return True  # Fallback: assume audio exists if ffprobe is unavailable.


def _terminate_process(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            pass
        proc.kill()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        pass


def _cleanup_outputs(paths: Iterable[Path] | None) -> None:
    if not paths:
        return
    for p in paths:
        try:
            discard(p)
        except OSError:
            pass


def _inject_progress_flags(cmd: list[str]) -> list[str]:
    if len(cmd) < 2 or "-progress" in cmd:
        return list(cmd)
    return [cmd[0], "-nostats", "-progress", "pipe:1", *cmd[1:]]


def run_ffmpeg_with_progress(
    cmd: list[str],
    *,
    total_duration: float = 0.0,
    timeout: int = 600,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
    output_paths: Iterable[Path] | None = None,
    cleanup_glob: tuple[Path, str] | None = None,
) -> tuple[bool, str, bool]:
    """Run FFmpeg with live ``-progress pipe:1`` streaming and hard cancel support.

    Returns ``(ok, error_message, cancelled)``.
    """
    full_cmd = _inject_progress_flags(cmd)
    cleanup_list = list(output_paths) if output_paths else []

    def _cleanup() -> None:
        _cleanup_outputs(cleanup_list)
        if cleanup_glob is not None:
            folder, pattern = cleanup_glob
            try:
                _cleanup_outputs(folder.glob(pattern))
            except OSError:
                pass

    stderr_chunks: list[str] = []
    started = time.monotonic()
    throttle = ProgressThrottle(0.12)
    out_time_sec = 0.0
    speed: float | None = None
    cancelled = False
    timed_out = False

    try:
        proc = subprocess.Popen(
            full_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_no_window_flags(),
        )
    except OSError as exc:
        return False, str(exc), False

    def _read_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                stderr_chunks.append(line)
                if len(stderr_chunks) > 120:
                    del stderr_chunks[:-80]
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
    stderr_thread.start()

    def _emit_snapshot(force: bool = False, done: bool = False) -> None:
        if progress_callback is None:
            return
        elapsed = max(0.0, time.monotonic() - started)
        pct: float | None = None
        eta: float | None = None
        if done:
            pct = 100.0
            eta = 0.0
        elif total_duration > 0.0:
            frac = max(0.0, min(0.995, out_time_sec / total_duration))
            pct = frac * 100.0
            eta = eta_from_fraction(elapsed, frac)
        if not throttle.ready(100 if done else int(pct or 0), 100, force=force):
            return
        try:
            progress_callback({
                "percent": pct,
                "done_seconds": out_time_sec,
                "total_seconds": max(0.0, total_duration),
                "speed": speed,
                "eta_seconds": eta,
                "elapsed_seconds": elapsed,
            })
        except Exception:
            pass

    def _watchdog() -> None:
        nonlocal cancelled, timed_out
        while proc.poll() is None:
            if should_stop is not None and should_stop():
                cancelled = True
                _terminate_process(proc)
                return
            if timeout and (time.monotonic() - started) > timeout:
                timed_out = True
                _terminate_process(proc)
                return
            time.sleep(0.15)

    watch_thread = threading.Thread(target=_watchdog, daemon=True)
    watch_thread.start()

    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if should_stop is not None and should_stop():
                    cancelled = True
                    _terminate_process(proc)
                    break
                parsed = parse_ffmpeg_progress_line(raw_line)
                if parsed is None:
                    continue
                key, val = parsed
                if key == "out_time_us":
                    try:
                        out_time_sec = max(out_time_sec, int(val) / 1_000_000.0)
                    except ValueError:
                        pass
                elif key == "out_time_ms":
                    try:
                        # Older ffmpeg versions report microseconds under out_time_ms.
                        out_time_sec = max(out_time_sec, int(val) / 1_000_000.0)
                    except ValueError:
                        pass
                elif key == "speed":
                    parsed_speed = parse_ffmpeg_speed(val)
                    if parsed_speed is not None:
                        speed = parsed_speed
                elif key == "progress":
                    _emit_snapshot(force=(val == "end"), done=(val == "end"))
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process(proc)
    finally:
        watch_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)

    if cancelled:
        _cleanup()
        return False, "İşlem iptal edildi.", True
    if timed_out:
        _cleanup()
        return False, f"FFmpeg zaman aşımı ({timeout} sn).", False
    if proc.returncode != 0:
        _cleanup()
        err_tail = [ln.strip() for ln in stderr_chunks if ln.strip()]
        msg = "\n".join(err_tail[-4:]) if err_tail else f"FFmpeg çıkış kodu: {proc.returncode}"
        return False, msg, False
    return True, "", False


def _run_ffmpeg(
    cmd: list[str],
    timeout: int = 600,
    *,
    total_duration: float = 0.0,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
    output_paths: Iterable[Path] | None = None,
    cleanup_glob: tuple[Path, str] | None = None,
) -> tuple[bool, str, bool]:
    return run_ffmpeg_with_progress(
        cmd,
        total_duration=total_duration,
        timeout=timeout,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=output_paths,
        cleanup_glob=cleanup_glob,
    )


def _resolve_output_dir(src: Path, output_dir: str | Path | None) -> Path:
    target_dir = Path(output_dir) if output_dir else src.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def _normalize_format(fmt: str | None, fallback: str = "mp3") -> str:
    cleaned = (fmt or fallback).strip().lower().lstrip(".")
    return cleaned if cleaned in _VALID_AUDIO_FMTS else fallback


def _audio_codec_args(fmt: str, bitrate: str | None = None) -> list[str]:
    if fmt == "wav":
        return ["-c:a", "pcm_s16le"]
    if fmt == "flac":
        return ["-c:a", "flac"]
    spec = format_spec(fmt)
    effective_br = (bitrate or "").strip() or spec["default_bitrate"] or "192k"
    if fmt == "opus":
        return ["-c:a", "libopus", "-b:a", effective_br, "-vbr", "on"]
    if fmt == "m4a":
        return ["-c:a", "aac", "-b:a", effective_br]
    return ["-c:a", "libmp3lame", "-b:a", effective_br]


def _safe_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _fail(
    tool: str,
    inputs: list[Path],
    error: str,
    orig_size: int = 0,
    *,
    cancelled: bool = False,
) -> MediaToolResult:
    return MediaToolResult(
        ok=False,
        tool=tool,
        input_paths=inputs,
        original_size=orig_size,
        error=error,
        cancelled=cancelled,
    )


def extract_audio_from_video(
    video_path: str | Path,
    *,
    output_format: str = "mp3",
    sample_rate: int = 48_000,
    channels: int = 1,
    bitrate: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Extract the audio track from a video file into an audio format."""
    src = Path(video_path)
    if not src.is_file():
        return _fail("extract_audio", [src], f"Video dosyası bulunamadı: {src}")
    fmt = _normalize_format(output_format, "mp3")
    sr = _snap_sample_rate(fmt, int(sample_rate))
    ch = 2 if int(channels) == 2 else 1
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}.{fmt}")
    orig_size = _safe_size(src)
    total_duration = probe_duration(src)

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-ar", str(sr),
        "-ac", str(ch),
        *_audio_codec_args(fmt, bitrate),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("extract_audio", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("extract_audio", [src], err or "Ses çıkarılamadı.", orig_size)
    ch_label = "Stereo" if ch == 2 else "Mono"
    return MediaToolResult(
        ok=True,
        tool="extract_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{fmt.upper()} · {format_sample_rate_label(sr)} · {ch_label}",
    )


def convert_audio_format(
    audio_path: str | Path,
    *,
    output_format: str = "mp3",
    sample_rate: int = 48_000,
    channels: int = 1,
    bitrate: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Convert any audio file between WAV, MP3, OPUS, FLAC, and M4A."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("convert_audio", [src], f"Ses dosyası bulunamadı: {src}")
    fmt = _normalize_format(output_format, "mp3")
    sr = _snap_sample_rate(fmt, int(sample_rate))
    ch = 2 if int(channels) == 2 else 1
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}_conv.{fmt}" if src.suffix.lower() == f".{fmt}" else f"{src.stem}.{fmt}")
    orig_size = _safe_size(src)
    total_duration = probe_duration(src)

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-ar", str(sr),
        "-ac", str(ch),
        *_audio_codec_args(fmt, bitrate),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("convert_audio", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("convert_audio", [src], err or "Biçim dönüştürülemedi.", orig_size)
    ch_label = "Stereo" if ch == 2 else "Mono"
    return MediaToolResult(
        ok=True,
        tool="convert_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{fmt.upper()} · {format_sample_rate_label(sr)} · {ch_label}",
    )


def trim_audio(
    audio_path: str | Path,
    *,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    output_format: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Cut a time range ``[start_sec, end_sec]`` from an audio file."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("trim_audio", [src], f"Ses dosyası bulunamadı: {src}")
    start = max(0.0, float(start_sec or 0.0))
    if end_sec is not None and float(end_sec) <= start:
        return _fail("trim_audio", [src], "Bitiş süresi başlangıç süresinden büyük olmalıdır.")
    fmt = _normalize_format(output_format or src.suffix, "wav")
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}_trim.{fmt}")
    orig_size = _safe_size(src)
    src_duration = probe_duration(src)
    expected_duration = (
        max(0.0, float(end_sec) - start)
        if end_sec is not None
        else max(0.0, src_duration - start)
    )

    cmd = [_ffmpeg_path(), "-y", "-ss", f"{start:.3f}", "-i", str(src)]
    if end_sec is not None:
        cmd.extend(["-t", f"{float(end_sec) - start:.3f}"])
    cmd.extend(["-vn", *_audio_codec_args(fmt), str(out)])

    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=expected_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("trim_audio", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("trim_audio", [src], err or "Ses kırpılamadı.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="trim_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{start:.1f}s → {f'{float(end_sec):.1f}s' if end_sec is not None else 'end'}",
    )


def split_audio_segments(
    audio_path: str | Path,
    *,
    segment_seconds: float = 300.0,
    output_format: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Split an audio file into equal-length segments."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("split_audio", [src], f"Ses dosyası bulunamadı: {src}")
    seg_sec = max(1.0, float(segment_seconds or 60.0))
    fmt = _normalize_format(output_format or src.suffix, "wav")
    out_dir = _resolve_output_dir(src, output_dir)
    prefix = f"{src.stem}_part_"
    pattern = out_dir / f"{prefix}%03d.{fmt}"
    orig_size = _safe_size(src)
    total_duration = probe_duration(src)

    attempt_idx = 1
    while any(out_dir.glob(f"{prefix}*.{fmt}")):
        prefix = f"{src.stem}_part{attempt_idx}_"
        pattern = out_dir / f"{prefix}%03d.{fmt}"
        attempt_idx += 1

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-f", "segment",
        "-segment_time", f"{seg_sec:.3f}",
        "-reset_timestamps", "1",
        *_audio_codec_args(fmt),
        str(pattern),
    ]
    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        cleanup_glob=(out_dir, f"{prefix}*.{fmt}"),
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("split_audio", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    parts = sorted(out_dir.glob(f"{prefix}*.{fmt}"))
    if not ok or not parts:
        _cleanup_outputs(parts)
        return _fail("split_audio", [src], err or "Ses bölünemedi.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="split_audio",
        input_paths=[src],
        output_path=parts[0],
        output_paths=parts,
        original_size=orig_size,
        output_size=sum(_safe_size(p) for p in parts),
        duration_seconds=elapsed,
        summary=f"{len(parts)} × {seg_sec:.0f}s",
    )


def merge_audio_files(
    audio_paths: list[str | Path],
    *,
    gap_seconds: float = 0.0,
    output_format: str = "wav",
    sample_rate: int = 48_000,
    channels: int = 1,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Concatenate multiple audio files (mixed formats safe) with optional silence gap."""
    inputs = [Path(p) for p in audio_paths]
    if len(inputs) < 2:
        return _fail("merge_audio", inputs, "Birleştirmek için en az 2 ses dosyası gerekir.")
    missing = [p for p in inputs if not p.is_file()]
    if missing:
        return _fail("merge_audio", inputs, f"Ses dosyası bulunamadı: {missing[0]}")

    fmt = _normalize_format(output_format, "wav")
    sr = _snap_sample_rate(fmt, int(sample_rate))
    ch = 2 if int(channels) == 2 else 1
    layout = "stereo" if ch == 2 else "mono"
    gap = max(0.0, float(gap_seconds or 0.0))

    out_dir = _resolve_output_dir(inputs[0], output_dir)
    out = unique_path(out_dir, f"{inputs[0].stem}_merged.{fmt}")
    orig_size = sum(_safe_size(p) for p in inputs)
    total_duration = sum(probe_duration(p) for p in inputs) + gap * max(0, len(inputs) - 1)

    cmd: list[str] = [_ffmpeg_path(), "-y"]
    for src in inputs:
        cmd.extend(["-i", str(src)])

    filter_parts: list[str] = []
    concat_labels: list[str] = []
    for idx in range(len(inputs)):
        label = f"a{idx}"
        filter_parts.append(
            f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates={sr}:channel_layouts={layout}[{label}]"
        )
        concat_labels.append(f"[{label}]")
        if gap > 0.01 and idx < len(inputs) - 1:
            glabel = f"g{idx}"
            filter_parts.append(
                f"anullsrc=r={sr}:cl={layout}:d={gap:.3f}[{glabel}]"
            )
            concat_labels.append(f"[{glabel}]")

    total_streams = len(concat_labels)
    filter_parts.append(f"{''.join(concat_labels)}concat=n={total_streams}:v=0:a=1[outa]")

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[outa]",
        *_audio_codec_args(fmt),
        str(out),
    ])

    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("merge_audio", inputs, "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("merge_audio", inputs, err or "Ses dosyaları birleştirilemedi.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="merge_audio",
        input_paths=inputs,
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{len(inputs)} → {fmt.upper()}",
    )


def enhance_audio(
    audio_path: str | Path,
    *,
    normalize: bool = True,
    denoise: bool = True,
    trim_silence: bool = False,
    output_format: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Apply loudness normalization, FFT denoise, and/or silence trimming."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("enhance_audio", [src], f"Ses dosyası bulunamadı: {src}")
    filters: list[str] = []
    if denoise:
        filters.extend(["highpass=f=80", "afftdn=nf=-25"])
    if trim_silence:
        filters.append("silenceremove=stop_periods=-1:stop_duration=0.6:stop_threshold=-42dB")
    if normalize:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if not filters:
        return _fail("enhance_audio", [src], "En az bir iyileştirme seçeneği etkin olmalıdır.")

    fmt = _normalize_format(output_format or src.suffix, "wav")
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}_enhanced.{fmt}")
    orig_size = _safe_size(src)
    total_duration = probe_duration(src)

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-af", ",".join(filters),
        *_audio_codec_args(fmt),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("enhance_audio", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("enhance_audio", [src], err or "Ses iyileştirilemedi.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="enhance_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=fmt.upper(),
    )


def mux_video_media(
    video_path: str | Path,
    *,
    audio_path: str | Path | None = None,
    subtitle_path: str | Path | None = None,
    replace_audio: bool = True,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Losslessly remux a video with a new audio track and/or soft subtitles."""
    vsrc = Path(video_path)
    asrc = Path(audio_path) if audio_path else None
    ssrc = Path(subtitle_path) if subtitle_path else None
    inputs = [p for p in (vsrc, asrc, ssrc) if p is not None]

    if not vsrc.is_file():
        return _fail("mux_video", inputs, f"Video dosyası bulunamadı: {vsrc}")
    if asrc is None and ssrc is None:
        return _fail("mux_video", inputs, "En az bir ses veya altyazı dosyası seçilmelidir.")
    if asrc is not None and not asrc.is_file():
        return _fail("mux_video", inputs, f"Ses dosyası bulunamadı: {asrc}")
    if ssrc is not None and not ssrc.is_file():
        return _fail("mux_video", inputs, f"Altyazı dosyası bulunamadı: {ssrc}")

    ext = vsrc.suffix.lower()
    # Keep MKV/WebM compatible containers instead of forcing VP9/Opus into MP4.
    if ext in {".mkv", ".webm", ".avi"}:
        out_ext = ".mkv"
    else:
        out_ext = ".mp4"
    out_dir = _resolve_output_dir(vsrc, output_dir)
    out = unique_path(out_dir, f"{vsrc.stem}_muxed{out_ext}")
    orig_size = _safe_size(vsrc)
    total_duration = probe_duration(vsrc)

    cmd: list[str] = [_ffmpeg_path(), "-y", "-i", str(vsrc)]
    idx_audio = None
    idx_sub = None
    next_idx = 1
    if asrc is not None:
        cmd.extend(["-i", str(asrc)])
        idx_audio = next_idx
        next_idx += 1
    if ssrc is not None:
        cmd.extend(["-i", str(ssrc)])
        idx_sub = next_idx
        next_idx += 1

    video_has_audio = has_audio_stream(vsrc) if (idx_audio is not None and not replace_audio) else False
    if idx_audio is not None and not replace_audio and video_has_audio:
        cmd.extend([
            "-filter_complex", f"[0:a][{idx_audio}:a]amix=inputs=2:duration=first[aout]",
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:a", "aac", "-b:a", "192k",
        ])
    elif idx_audio is not None:
        cmd.extend([
            "-map", "0:v:0",
            "-map", f"{idx_audio}:a:0",
            "-c:a", "aac", "-b:a", "192k",
        ])
    else:
        cmd.extend(["-map", "0:v:0", "-map", "0:a?", "-c:a", "copy"])

    if idx_sub is not None:
        sub_codec = "srt" if out_ext == ".mkv" else "mov_text"
        cmd.extend(["-map", f"{idx_sub}:0", "-c:s", sub_codec])

    cmd.extend(["-c:v", "copy", str(out)])

    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=total_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("mux_video", inputs, "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("mux_video", inputs, err or "Video birleştirilemedi.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="mux_video",
        input_paths=inputs,
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=out_ext.lstrip(".").upper(),
    )


def _atempo_chain(speed: float) -> str:
    """Build FFmpeg atempo filter chain supporting any positive speed safely."""
    factor = max(0.25, min(4.0, float(speed or 1.0)))
    parts: list[str] = []
    while factor > 2.0:
        parts.append("atempo=2.0")
        factor /= 2.0
    while factor < 0.5:
        parts.append("atempo=0.5")
        factor /= 0.5
    parts.append(f"atempo={factor:.4f}")
    return ",".join(parts)


def change_audio_tempo(
    audio_path: str | Path,
    *,
    speed: float = 1.25,
    output_format: str | None = None,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> MediaToolResult:
    """Adjust audio tempo without shifting pitch via FFmpeg ``atempo``."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("tempo", [src], f"Ses dosyası bulunamadı: {src}")
    spd = max(0.5, min(2.0, float(speed or 1.0)))
    fmt = _normalize_format(output_format or src.suffix, "mp3")
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}_{spd:.2f}x.{fmt}")
    orig_size = _safe_size(src)
    src_duration = probe_duration(src)
    expected_duration = (src_duration / spd) if src_duration > 0 else 0.0

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-af", _atempo_chain(spd),
        *_audio_codec_args(fmt),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err, cancelled = _run_ffmpeg(
        cmd,
        total_duration=expected_duration,
        progress_callback=progress_callback,
        should_stop=should_stop,
        output_paths=[out],
    )
    elapsed = time.perf_counter() - t0
    if cancelled:
        return _fail("tempo", [src], "İşlem iptal edildi.", orig_size, cancelled=True)
    if not ok or not out.is_file():
        return _fail("tempo", [src], err or "Hız ayarlanamadı.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="tempo",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{spd:.2f}× · {fmt.upper()}",
    )
