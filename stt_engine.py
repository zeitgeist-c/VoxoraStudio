"""Voxora Studio — Speech-to-Text (STT) engine router and output formatters."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app import stt_engines as stt_registry

log = logging.getLogger(__name__)

__all__ = [
    "TranscriptSegment",
    "TranscriptResult",
    "format_srt_timestamp",
    "format_vtt_timestamp",
    "format_short_timestamp",
    "format_txt",
    "format_srt",
    "format_vtt",
    "format_json",
    "STTEngine",
]


@dataclass(frozen=True)
class TranscriptSegment:
    """One timed piece of transcribed speech."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptResult:
    """Complete transcription output returned by STTEngine."""

    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str = "auto"
    engine_key: str = stt_registry.DEFAULT_STT_ENGINE
    duration_sec: float = 0.0

    @property
    def has_timestamps(self) -> bool:
        return bool(self.segments)


def _split_time(seconds: float) -> tuple[int, int, int, int]:
    total_ms = max(0, int(round(float(seconds or 0.0) * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return hours, minutes, secs, ms


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp ``HH:MM:SS,mmm``."""
    h, m, s, ms = _split_time(seconds)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_vtt_timestamp(seconds: float) -> str:
    """Format seconds as WebVTT timestamp ``HH:MM:SS.mmm``."""
    h, m, s, ms = _split_time(seconds)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def format_short_timestamp(seconds: float) -> str:
    """Format seconds as compact ``MM:SS.d`` for plain-text preview."""
    h, m, s, ms = _split_time(seconds)
    total_m = h * 60 + m
    tenths = ms // 100
    return f"{total_m:02d}:{s:02d}.{tenths}"


def format_txt(result: TranscriptResult, *, include_timestamps: bool = False) -> str:
    """Format transcript as plain text, optionally with inline timestamps."""
    if include_timestamps and result.segments:
        lines = [
            f"[{format_short_timestamp(seg.start)} → {format_short_timestamp(seg.end)}] {seg.text.strip()}"
            for seg in result.segments
            if seg.text.strip()
        ]
        if lines:
            return "\n".join(lines)
    return (result.text or "").strip()


def format_srt(result: TranscriptResult) -> str:
    """Format transcript segments as SubRip (`.srt`) subtitles."""
    segments = [seg for seg in result.segments if seg.text.strip()]
    if not segments:
        raise ValueError("Bu çıktıda zaman damgalı segment yok; SRT oluşturulamaz.")
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_ts = format_srt_timestamp(seg.start)
        end_ts = format_srt_timestamp(max(seg.end, seg.start))
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{seg.text.strip()}")
    return "\n\n".join(blocks) + "\n"


def format_vtt(result: TranscriptResult) -> str:
    """Format transcript segments as WebVTT (`.vtt`) subtitles."""
    segments = [seg for seg in result.segments if seg.text.strip()]
    if not segments:
        raise ValueError("Bu çıktıda zaman damgalı segment yok; VTT oluşturulamaz.")
    blocks = ["WEBVTT"]
    for seg in segments:
        start_ts = format_vtt_timestamp(seg.start)
        end_ts = format_vtt_timestamp(max(seg.end, seg.start))
        blocks.append(f"{start_ts} --> {end_ts}\n{seg.text.strip()}")
    return "\n\n".join(blocks) + "\n"


def format_json(result: TranscriptResult) -> str:
    """Format transcript as UTF-8 structured JSON."""
    payload = {
        "engine": result.engine_key,
        "language": result.language,
        "duration_sec": round(float(result.duration_sec or 0.0), 3),
        "text": (result.text or "").strip(),
        "segments": [
            {
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": seg.text.strip(),
            }
            for seg in result.segments
            if seg.text.strip()
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _stt_weights_dir(engine_key: str) -> Path:
    from app import model_manager

    return model_manager.stt_weights_dir(engine_key)


class STTEngine:
    """Router for local STT engines with capability-safe timestamp handling."""

    def __init__(
        self,
        engine_name: str | None = None,
        status_callback: Callable[[str], None] | None = None,
    ):
        self.engine_spec = stt_registry.spec(engine_name or stt_registry.DEFAULT_STT_ENGINE)
        self.engine_name = self.engine_spec.key
        self._status_callback = status_callback

    def _status(self, message: str) -> None:
        log.info(message)
        if self._status_callback:
            self._status_callback(message)

    def transcribe(
        self,
        audio_path: str,
        *,
        language: str | None = None,
        timestamps: bool = False,
        progress_callback: Callable[[int, str, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> TranscriptResult:
        """Transcribe an audio/video file using the selected STT engine."""
        source = Path(audio_path)
        if not source.is_file():
            raise FileNotFoundError(f"Ses dosyası bulunamadı: {audio_path}")

        use_timestamps = bool(timestamps and self.engine_spec.timestamps)
        lang = None if not language or language == "auto" else language

        if self.engine_spec.runtime == "whisper_cpp":
            return self._transcribe_whisper_turbo(
                source,
                lang,
                use_timestamps,
                progress_callback=progress_callback,
                should_stop=should_stop,
            )

        weights = _stt_weights_dir(self.engine_name)
        if not weights.is_dir():
            hint = " (Hugging Face hesap onayı/token gerektirir.)" if self.engine_spec.gated else ""
            raise RuntimeError(
                f"{self.engine_spec.label} model dosyaları kurulu değil.{hint} "
                f"Modeller ▸ Sesten Yazıya (STT) bölümünden indirebilirsiniz."
            )

        if self.engine_spec.runtime == "onnx":
            from app import balbal_onnx

            if progress_callback:
                progress_callback(5, "Model yükleniyor", self.engine_spec.label)
            engine = balbal_onnx.BalbalOnnxEngine(
                weights, status_callback=self._status
            ).load()
            text, raw_segments, duration_sec = engine.transcribe(
                source,
                timestamps=use_timestamps,
                progress_callback=progress_callback,
                should_stop=should_stop,
            )
            segments = [
                TranscriptSegment(start=float(s), end=float(e), text=txt)
                for s, e, txt in raw_segments
            ]
            return TranscriptResult(
                text=text,
                segments=segments,
                language=language or ("tr" if "tr" in self.engine_spec.languages else "auto"),
                engine_key=self.engine_name,
                duration_sec=duration_sec,
            )

        if self.engine_spec.runtime in ("sherpa_onnx", "qwen_asr"):
            from app import sherpa_stt

            if progress_callback:
                progress_callback(5, "Model yükleniyor", self.engine_spec.label)
            engine = sherpa_stt.SherpaSttEngine(
                self.engine_name,
                weights,
                status_callback=self._status,
            ).load(language=lang)
            text, raw_segments, duration_sec = engine.transcribe(
                source,
                language=lang,
                timestamps=use_timestamps,
                progress_callback=progress_callback,
                should_stop=should_stop,
            )
            segments = [
                TranscriptSegment(start=float(s), end=float(e), text=txt)
                for s, e, txt in raw_segments
            ]
            return TranscriptResult(
                text=text,
                segments=segments,
                language=language or (self.engine_spec.languages[0] if len(self.engine_spec.languages) == 1 else "auto"),
                engine_key=self.engine_name,
                duration_sec=duration_sec,
            )

        raise RuntimeError(
            f"{self.engine_spec.label} çalışma zamanı ({self.engine_spec.runtime}) henüz kurulu değil."
        )

    def _transcribe_whisper_turbo(
        self,
        source: Path,
        language: str | None,
        use_timestamps: bool,
        *,
        progress_callback: Callable[[int, str, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> TranscriptResult:
        weights = _stt_weights_dir(self.engine_name)
        try:
            from faster_whisper import WhisperModel  # type: ignore
        except ImportError:
            WhisperModel = None

        if WhisperModel is not None:
            from app import hardware

            model_ref = str(weights) if weights.is_dir() else "large-v3-turbo"
            if progress_callback:
                progress_callback(5, "Model yükleniyor", self.engine_spec.label)
            model = None
            active_device = "cpu"
            if hardware.detect().cuda:
                for ct in ("float16", "int8_float16", "int8"):
                    try:
                        self._status(f"{self.engine_spec.label} (CUDA/{ct}) yükleniyor…")
                        model = WhisperModel(model_ref, device="cuda", compute_type=ct)
                        active_device = f"cuda/{ct}"
                        break
                    except Exception as exc:
                        log.warning("Whisper CUDA (%s) yüklenemedi: %s", ct, exc)
            if model is None:
                self._status(f"{self.engine_spec.label} (CPU/int8) yükleniyor…")
                model = WhisperModel(model_ref, device="cpu", compute_type="int8")
                active_device = "cpu/int8"
            self._status(f"Ses dosyası yazıya çevriliyor ({active_device})…")
            if progress_callback:
                progress_callback(15, "Yazıya çevriliyor", active_device)
            raw_segments, info = model.transcribe(str(source), language=language)
            total_dur = float(getattr(info, "duration", 0.0) or 0.0)
            segments: list[TranscriptSegment] = []
            text_parts: list[str] = []
            for seg in raw_segments:
                if should_stop and should_stop():
                    raise RuntimeError("CANCELLED")
                piece = (seg.text or "").strip()
                if not piece:
                    continue
                text_parts.append(piece)
                if total_dur > 0 and progress_callback:
                    pct = int(15 + 80 * min(1.0, float(seg.end) / total_dur))
                    snippet = piece[:60] + ("…" if len(piece) > 60 else "")
                    progress_callback(pct, "Yazıya çevriliyor", snippet)
                if use_timestamps:
                    segments.append(
                        TranscriptSegment(
                            start=float(seg.start),
                            end=float(seg.end),
                            text=piece,
                        )
                    )
            if progress_callback:
                progress_callback(100, "Tamamlandı", "")
            return TranscriptResult(
                text=" ".join(text_parts).strip(),
                segments=segments,
                language=str(getattr(info, "language", language or "auto")),
                engine_key=self.engine_name,
                duration_sec=total_dur,
            )

        raise RuntimeError(
            "Whisper large-v3-turbo çalışma zamanı (faster-whisper / whisper.cpp) kurulu değil. "
            "Modeller ▸ Sesten Yazıya (STT) bölümünden motor paketini kurabilirsiniz."
        )
