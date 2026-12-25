"""Shared live progress snapshot and formatting helpers for Voxora Studio jobs."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

__all__ = [
    "JobProgress",
    "format_duration",
    "format_speed",
    "eta_from_fraction",
    "parse_ffmpeg_progress_line",
    "parse_ffmpeg_speed",
]


def format_duration(seconds: float, lang: str = "en") -> str:
    """Locale-aware compact duration string for elapsed/remaining readouts."""
    total = max(0, int(round(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if lang == "tr":
        if hours:
            return f"{hours} sa {minutes} dk"
        if minutes:
            return f"{minutes} dk {secs:02d} sn"
        return f"{secs} sn"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def format_speed(rate: float, lang: str = "en") -> str:
    """Real-time multiplier like '2,4×' (TR) or '2.4×' (EN)."""
    text = f"{rate:.1f}"
    if lang == "tr":
        text = text.replace(".", ",")
    return f"{text}×"


def eta_from_fraction(elapsed: float, fraction: float) -> float | None:
    """Estimate remaining seconds from elapsed time and completed fraction."""
    if elapsed < 0.5 or fraction <= 0.02 or fraction >= 1.0:
        return None
    return max(0.0, elapsed * (1.0 - fraction) / fraction)


def parse_ffmpeg_speed(raw: str) -> float | None:
    """Parse an FFmpeg progress speed token such as '4.23x' or 'N/A'."""
    text = (raw or "").strip().lower()
    if not text or text == "n/a":
        return None
    if text.endswith("x"):
        text = text[:-1].strip()
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_ffmpeg_progress_line(line: str) -> tuple[str, str] | None:
    """Split a single ``-progress pipe:1`` key=value line."""
    text = (line or "").strip()
    if not text or "=" not in text:
        return None
    key, value = text.split("=", 1)
    key = key.strip()
    if not key:
        return None
    return key, value.strip()


@dataclass
class JobProgress:
    """Snapshot rendered by the bottom ActivityProgressBar."""

    job_id: str
    title: str
    stage: str
    percent: float | None = None      # 0..100 when determinate, None when indeterminate
    done_seconds: float = 0.0
    total_seconds: float = 0.0
    speed: float | None = None        # e.g. 2.4 means 2.4x real time
    eta_seconds: float | None = None
    elapsed_seconds: float | None = None
    done_items: int = 0
    total_items: int = 0
    cancellable: bool = False
    detail: str = ""
    title_key: str = ""
    stage_key: str = ""
    detail_key: str = ""
    detail_counts: tuple[int, int] | None = None
    active: bool = True
    failed: bool = False
    timestamp: float = field(default_factory=time.monotonic)
