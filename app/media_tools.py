"""Offline FFmpeg-powered audio & video studio tools for Voxora Studio.

All operations reuse the bundled ``ffmpeg.exe`` / ``ffprobe.exe`` (or PATH
fallback) without any extra Python dependencies or network calls.
"""
from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from shutil import which

from audio_compressor import _ffmpeg_path, _no_window_flags, ffmpeg_available
from file_utils import bundled_bin, unique_path

log = logging.getLogger(__name__)

__all__ = [
    "AUDIO_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "SUBTITLE_EXTENSIONS",
    "MediaToolResult",
    "ffprobe_path",
    "probe_duration",
    "ffmpeg_available",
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


def _run_ffmpeg(cmd: list[str], timeout: int = 600) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_no_window_flags(),
        )
    except subprocess.TimeoutExpired:
        return False, f"FFmpeg zaman aşımı ({timeout} sn)."
    except OSError as exc:
        return False, str(exc)
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = "\n".join(err_tail[-4:]) if err_tail else f"FFmpeg exit code {proc.returncode}"
        return False, msg
    return True, ""


def _resolve_output_dir(src: Path, output_dir: str | Path | None) -> Path:
    target_dir = Path(output_dir) if output_dir else src.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def _normalize_format(fmt: str | None, fallback: str = "mp3") -> str:
    cleaned = (fmt or fallback).strip().lower().lstrip(".")
    return cleaned if cleaned in _VALID_AUDIO_FMTS else fallback


def _audio_codec_args(fmt: str, bitrate: str = "192k") -> list[str]:
    if fmt == "wav":
        return ["-c:a", "pcm_s16le"]
    if fmt == "flac":
        return ["-c:a", "flac"]
    if fmt == "opus":
        return ["-c:a", "libopus", "-b:a", bitrate or "64k", "-vbr", "on"]
    if fmt == "m4a":
        return ["-c:a", "aac", "-b:a", bitrate or "192k"]
    return ["-c:a", "libmp3lame", "-b:a", bitrate or "192k"]


def _safe_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _fail(tool: str, inputs: list[Path], error: str, orig_size: int = 0) -> MediaToolResult:
    return MediaToolResult(
        ok=False,
        tool=tool,
        input_paths=inputs,
        original_size=orig_size,
        error=error,
    )


def extract_audio_from_video(
    video_path: str | Path,
    *,
    output_format: str = "mp3",
    sample_rate: int = 48_000,
    channels: int = 1,
    bitrate: str = "192k",
    output_dir: str | Path | None = None,
) -> MediaToolResult:
    """Extract the audio track from a video file into an audio format."""
    src = Path(video_path)
    if not src.is_file():
        return _fail("extract_audio", [src], f"Video dosyası bulunamadı: {src}")
    fmt = _normalize_format(output_format, "mp3")
    if fmt == "m4a":
        fmt = "mp3"
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}.{fmt}")
    orig_size = _safe_size(src)

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-ar", str(int(sample_rate)),
        "-ac", str(int(channels)),
        *_audio_codec_args(fmt, bitrate),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
    if not ok or not out.is_file():
        return _fail("extract_audio", [src], err or "Ses çıkarılamadı.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="extract_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{fmt.upper()} · {int(sample_rate) // 1000} kHz",
    )


def convert_audio_format(
    audio_path: str | Path,
    *,
    output_format: str = "mp3",
    sample_rate: int = 48_000,
    channels: int = 1,
    bitrate: str = "192k",
    output_dir: str | Path | None = None,
) -> MediaToolResult:
    """Convert any audio file between WAV, MP3, OPUS, FLAC, and M4A."""
    src = Path(audio_path)
    if not src.is_file():
        return _fail("convert_audio", [src], f"Ses dosyası bulunamadı: {src}")
    fmt = _normalize_format(output_format, "mp3")
    out_dir = _resolve_output_dir(src, output_dir)
    out = unique_path(out_dir, f"{src.stem}_conv.{fmt}" if src.suffix.lower() == f".{fmt}" else f"{src.stem}.{fmt}")
    orig_size = _safe_size(src)

    cmd = [
        _ffmpeg_path(),
        "-y",
        "-i", str(src),
        "-vn",
        "-ar", str(int(sample_rate)),
        "-ac", str(int(channels)),
        *_audio_codec_args(fmt, bitrate),
        str(out),
    ]
    t0 = time.perf_counter()
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
    if not ok or not out.is_file():
        return _fail("convert_audio", [src], err or "Biçim dönüştürülemedi.", orig_size)
    return MediaToolResult(
        ok=True,
        tool="convert_audio",
        input_paths=[src],
        output_path=out,
        output_paths=[out],
        original_size=orig_size,
        output_size=_safe_size(out),
        duration_seconds=elapsed,
        summary=f"{fmt.upper()} · {int(sample_rate) // 1000} kHz",
    )


def trim_audio(
    audio_path: str | Path,
    *,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    output_format: str | None = None,
    output_dir: str | Path | None = None,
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

    cmd = [_ffmpeg_path(), "-y", "-ss", f"{start:.3f}", "-i", str(src)]
    if end_sec is not None:
        cmd.extend(["-t", f"{float(end_sec) - start:.3f}"])
    cmd.extend(["-vn", *_audio_codec_args(fmt), str(out)])

    t0 = time.perf_counter()
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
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

    # Remove stale files with identical prefix only if none existed; safer: use unique subdir?
    # Use a unique stem token if collisions exist.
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
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
    parts = sorted(out_dir.glob(f"{prefix}*.{fmt}"))
    if not ok or not parts:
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
) -> MediaToolResult:
    """Concatenate multiple audio files (mixed formats safe) with optional silence gap."""
    inputs = [Path(p) for p in audio_paths]
    if len(inputs) < 2:
        return _fail("merge_audio", inputs, "Birleştirmek için en az 2 ses dosyası gerekir.")
    missing = [p for p in inputs if not p.is_file()]
    if missing:
        return _fail("merge_audio", inputs, f"Ses dosyası bulunamadı: {missing[0]}")

    fmt = _normalize_format(output_format, "wav")
    sr = int(sample_rate)
    ch = 2 if int(channels) == 2 else 1
    layout = "stereo" if ch == 2 else "mono"
    gap = max(0.0, float(gap_seconds or 0.0))

    out_dir = _resolve_output_dir(inputs[0], output_dir)
    out = unique_path(out_dir, f"{inputs[0].stem}_merged.{fmt}")
    orig_size = sum(_safe_size(p) for p in inputs)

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
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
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
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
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
    out_ext = ".mkv" if ext == ".mkv" else ".mp4"
    out_dir = _resolve_output_dir(vsrc, output_dir)
    out = unique_path(out_dir, f"{vsrc.stem}_muxed{out_ext}")
    orig_size = _safe_size(vsrc)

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

    if idx_audio is not None and not replace_audio:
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

    cmd.extend(["-c:v", "copy", "-shortest", str(out)])

    t0 = time.perf_counter()
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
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
    ok, err = _run_ffmpeg(cmd)
    elapsed = time.perf_counter() - t0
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
