"""Offline CPU speech-to-text inference via ``sherpa-onnx``.

Supports the four non-Whisper, non-Balbal STT models in Voxora Studio without
PyTorch or Linux-only kernels:
- ``parakeet_v2`` / ``parakeet_v3`` (NeMo FastConformer-TDT INT8 ONNX)
- ``qwen3_asr`` (Qwen3-ASR 1.7B INT8 ONNX: conv_frontend + encoder + decoder + tokenizer)
- ``cohere_transcribe`` (Cohere Transcribe 14-lang INT8 ONNX)
"""
from __future__ import annotations

import logging
import os
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from app.balbal_onnx import SAMPLE_RATE, decode_audio_16k_mono

log = logging.getLogger(__name__)

__all__ = [
    "SUPPORTED_SHERPA_ENGINES",
    "group_token_timestamps",
    "SherpaSttEngine",
]

SUPPORTED_SHERPA_ENGINES = frozenset({
    "parakeet_v2",
    "parakeet_v3",
    "qwen3_asr",
    "cohere_transcribe",
})

_COHERE_VALID_LANGS = frozenset({
    "ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh",
})

_PARAKEET_SINGLE_MAX_SEC = 120.0
_PARAKEET_CHUNK_SEC = 90.0
_PARAKEET_OVERLAP_SEC = 2.0

_SEQ2SEQ_CHUNK_SEC = 25.0
_SEQ2SEQ_OVERLAP_SEC = 1.0


def _default_threads() -> int:
    return max(1, min(8, os.cpu_count() or 4))


def _find_file(root: Path, *candidates: str) -> Path | None:
    """Find the first matching file in ``root`` or up to two nested folder levels."""
    for rel in candidates:
        direct = root / rel
        if direct.is_file():
            return direct
    for name in candidates:
        base = Path(name).name
        try:
            for child in sorted(root.iterdir()):
                if not child.is_dir():
                    continue
                hit = child / base
                if hit.is_file():
                    return hit
                for grand in sorted(child.iterdir()):
                    if grand.is_dir() and (grand / base).is_file():
                        return grand / base
        except OSError:
            continue
    return None


def _find_tokenizer_dir(root: Path) -> Path | None:
    """Locate a Qwen3-ASR tokenizer directory containing vocab.json and merges.txt."""
    for cand in (root / "tokenizer", root):
        if (cand / "vocab.json").is_file() and (cand / "merges.txt").is_file():
            return cand
    try:
        for child in sorted(root.iterdir()):
            if child.is_dir() and (child / "vocab.json").is_file() and (child / "merges.txt").is_file():
                return child
    except OSError:
        pass
    return None


def _require(path: Path | None, label: str, root: Path) -> str:
    if path is None or not path.is_file():
        raise FileNotFoundError(f"Model dosyası bulunamadı ({label}): {root}")
    return str(path)


def _normalize_token(tok: str) -> str:
    return tok.replace("▁", " ").replace("Ġ", " ")


def _join_tokens(tokens: Sequence[str]) -> str:
    text = "".join(_normalize_token(t) for t in tokens)
    return " ".join(text.split()).strip()


def group_token_timestamps(
    tokens: Sequence[str],
    timestamps: Sequence[float],
    duration_sec: float,
    *,
    max_chars: int = 84,
    max_duration: float = 8.0,
    pause_gap_sec: float = 1.2,
    offset_sec: float = 0.0,
) -> list[tuple[float, float, str]]:
    """Group token-level timestamps into readable subtitle segments."""
    if not tokens or not timestamps or len(tokens) != len(timestamps):
        return []

    total_dur = max(0.0, float(duration_sec or 0.0))
    segments: list[tuple[float, float, str]] = []
    cur_tokens: list[str] = []
    seg_start = 0.0
    seg_last_ts = 0.0

    def _flush(end_ts: float) -> None:
        text = _join_tokens(cur_tokens)
        if not text:
            cur_tokens.clear()
            return
        start = max(0.0, offset_sec + seg_start)
        end = max(start, offset_sec + min(total_dur, end_ts) if total_dur > 0 else offset_sec + end_ts)
        segments.append((round(start, 3), round(end, 3), text))
        cur_tokens.clear()

    for idx, (tok, raw_ts) in enumerate(zip(tokens, timestamps)):
        ts = max(0.0, float(raw_ts))
        if cur_tokens and (ts - seg_last_ts) > pause_gap_sec:
            _flush(seg_last_ts + 0.25)

        if not cur_tokens:
            seg_start = ts
        cur_tokens.append(tok)
        seg_last_ts = ts

        joined = _join_tokens(cur_tokens)
        ends_sentence = joined.endswith((".", "!", "?"))
        too_long = len(joined) >= max_chars or (ts - seg_start) >= max_duration
        if (ends_sentence and len(joined) >= 12) or too_long:
            next_ts = float(timestamps[idx + 1]) if idx + 1 < len(timestamps) else (total_dur or ts + 0.35)
            end_ts = max(ts, min(next_ts, ts + 0.6))
            _flush(end_ts)

    if cur_tokens:
        tail_end = total_dur if total_dur > seg_last_ts else seg_last_ts + 0.35
        _flush(tail_end)

    return segments


def _iter_windows(
    total_samples: int,
    *,
    chunk_sec: float,
    overlap_sec: float,
    sample_rate: int = SAMPLE_RATE,
) -> list[tuple[int, int]]:
    chunk = max(sample_rate, int(round(chunk_sec * sample_rate)))
    overlap = max(0, min(chunk // 3, int(round(overlap_sec * sample_rate))))
    if total_samples <= chunk:
        return [(0, total_samples)]
    step = chunk - overlap
    windows: list[tuple[int, int]] = []
    pos = 0
    while pos < total_samples:
        end = min(total_samples, pos + chunk)
        windows.append((pos, end))
        if end >= total_samples:
            break
        pos += step
    return windows


def _append_dedup_words(existing: str, addition: str, max_overlap: int = 8) -> str:
    """Append ``addition`` to ``existing`` while trimming short boundary overlaps."""
    a = existing.strip()
    b = addition.strip()
    if not a:
        return b
    if not b:
        return a
    a_words = a.split()
    b_words = b.split()
    limit = min(max_overlap, len(a_words), len(b_words))
    best = 0
    for k in range(limit, 0, -1):
        if [w.lower().strip(".,!?;:") for w in a_words[-k:]] == [
            w.lower().strip(".,!?;:") for w in b_words[:k]
        ]:
            best = k
            break
    remainder = " ".join(b_words[best:]).strip()
    return f"{a} {remainder}".strip() if remainder else a


class SherpaSttEngine:
    """Offline STT runner backed by ``sherpa_onnx.OfflineRecognizer``."""

    def __init__(
        self,
        engine_key: str,
        weights_dir: Path,
        *,
        status_callback: Callable[[str], None] | None = None,
        num_threads: int | None = None,
    ):
        if engine_key not in SUPPORTED_SHERPA_ENGINES:
            raise ValueError(f"Desteklenmeyen sherpa-onnx motoru: {engine_key}")
        self.engine_key = engine_key
        self.weights_dir = Path(weights_dir)
        self._status_callback = status_callback
        self._num_threads = num_threads or _default_threads()
        self._recognizer = None
        self._cohere_lang = "en"

    def _status(self, message: str) -> None:
        log.info(message)
        if self._status_callback:
            self._status_callback(message)

    def _build_recognizer(self, language: str | None = None, provider: str = "cpu"):
        import sherpa_onnx  # type: ignore

        root = self.weights_dir
        if not root.is_dir():
            raise FileNotFoundError(f"Model klasörü bulunamadı: {root}")

        if self.engine_key in ("parakeet_v2", "parakeet_v3"):
            encoder = _require(
                _find_file(root, "encoder.int8.onnx", "encoder.onnx"),
                "encoder.int8.onnx",
                root,
            )
            decoder = _require(
                _find_file(root, "decoder.int8.onnx", "decoder.onnx"),
                "decoder.int8.onnx",
                root,
            )
            joiner = _require(
                _find_file(root, "joiner.int8.onnx", "joiner.onnx"),
                "joiner.int8.onnx",
                root,
            )
            tokens = _require(_find_file(root, "tokens.txt"), "tokens.txt", root)
            return sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=encoder,
                decoder=decoder,
                joiner=joiner,
                tokens=tokens,
                num_threads=self._num_threads,
                sample_rate=SAMPLE_RATE,
                feature_dim=128,
                decoding_method="greedy_search",
                provider=provider,
                model_type="nemo_transducer",
            )

        if self.engine_key == "cohere_transcribe":
            encoder = _require(
                _find_file(root, "encoder.int8.onnx", "encoder.onnx"),
                "encoder.int8.onnx",
                root,
            )
            decoder = _require(
                _find_file(root, "decoder.int8.onnx", "decoder.onnx"),
                "decoder.int8.onnx",
                root,
            )
            tokens = _require(_find_file(root, "tokens.txt"), "tokens.txt", root)
            lang = (language or "").strip().lower()
            self._cohere_lang = lang if lang in _COHERE_VALID_LANGS else "en"
            return sherpa_onnx.OfflineRecognizer.from_cohere_transcribe(
                encoder=encoder,
                decoder=decoder,
                tokens=tokens,
                num_threads=self._num_threads,
                language=self._cohere_lang,
                use_punct=True,
                use_itn=True,
                decoding_method="greedy_search",
                provider=provider,
            )

        # qwen3_asr
        conv_frontend = _require(
            _find_file(root, "conv_frontend.onnx"),
            "conv_frontend.onnx",
            root,
        )
        encoder = _require(
            _find_file(root, "encoder.int8.onnx", "encoder.onnx"),
            "encoder.int8.onnx",
            root,
        )
        decoder = _require(
            _find_file(root, "decoder.int8.onnx", "decoder.onnx"),
            "decoder.int8.onnx",
            root,
        )
        tok_dir = _find_tokenizer_dir(root)
        if tok_dir is None:
            raise FileNotFoundError(
                f"Model dosyası bulunamadı (tokenizer/vocab.json, merges.txt): {root}"
            )
        return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=conv_frontend,
            encoder=encoder,
            decoder=decoder,
            tokenizer=str(tok_dir),
            num_threads=self._num_threads,
            sample_rate=SAMPLE_RATE,
            feature_dim=128,
            decoding_method="greedy_search",
            provider=provider,
        )

    def load(self, *, language: str | None = None) -> SherpaSttEngine:
        from app import hardware

        providers = hardware.preferred_sherpa_providers()
        last_exc: Exception | None = None
        for provider in providers:
            try:
                self._status(f"{self.engine_key} ({provider.upper()}) yükleniyor…")
                self._recognizer = self._build_recognizer(language=language, provider=provider)
                self.active_provider = provider
                self._status(f"{self.engine_key} hazır ({provider.upper()}).")
                return self
            except Exception as exc:
                last_exc = exc
                log.warning("Sherpa STT %s (%s) başlatılamadı: %s", self.engine_key, provider, exc)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"{self.engine_key} yüklenemedi.")

    def _decode_chunk(self, samples: np.ndarray, *, language: str | None = None):
        stream = self._recognizer.create_stream()
        if self.engine_key == "cohere_transcribe":
            lang = (language or self._cohere_lang or "en").strip().lower()
            chosen = lang if lang in _COHERE_VALID_LANGS else self._cohere_lang
            if hasattr(stream, "set_option"):
                stream.set_option("language", chosen)
        stream.accept_waveform(SAMPLE_RATE, np.ascontiguousarray(samples, dtype=np.float32))
        self._recognizer.decode_stream(stream)
        return stream.result

    def transcribe(
        self,
        audio_path: str | Path,
        *,
        language: str | None = None,
        timestamps: bool = False,
        progress_callback=None,
        should_stop=None,
    ) -> tuple[str, list[tuple[float, float, str]], float]:
        """Transcribe ``audio_path`` and return ``(text, segments, duration_sec)``."""
        if self._recognizer is None:
            self.load(language=language)

        if progress_callback:
            progress_callback(10, "Ses hazırlanıyor", "16 kHz mono dönüşüm…")
        self._status("Ses dosyası hazırlanıyor…")
        samples = decode_audio_16k_mono(Path(audio_path))
        duration_sec = float(samples.size) / float(SAMPLE_RATE)

        if self.engine_key in ("parakeet_v2", "parakeet_v3"):
            windows = (
                [(0, int(samples.size))]
                if duration_sec <= _PARAKEET_SINGLE_MAX_SEC
                else _iter_windows(
                    int(samples.size),
                    chunk_sec=_PARAKEET_CHUNK_SEC,
                    overlap_sec=_PARAKEET_OVERLAP_SEC,
                )
            )
        else:
            windows = _iter_windows(
                int(samples.size),
                chunk_sec=_SEQ2SEQ_CHUNK_SEC,
                overlap_sec=_SEQ2SEQ_OVERLAP_SEC,
            )

        total_parts = len(windows)
        full_text = ""
        segments: list[tuple[float, float, str]] = []

        for idx, (start_i, end_i) in enumerate(windows, start=1):
            if should_stop and should_stop():
                raise RuntimeError("CANCELLED")
            pct = int(15 + 80 * min(1.0, float(idx - 1) / float(max(1, total_parts))))
            if total_parts > 1:
                self._status(f"Ses yazıya çevriliyor ({idx}/{total_parts})…")
                if progress_callback:
                    progress_callback(pct, "Yazıya çevriliyor", f"Parça {idx}/{total_parts}")
            else:
                self._status("Ses dosyası yazıya çevriliyor…")
                if progress_callback:
                    progress_callback(pct, "Yazıya çevriliyor", f"{duration_sec:.1f} sn")

            chunk = samples[start_i:end_i]
            offset_sec = float(start_i) / float(SAMPLE_RATE)
            chunk_dur = float(end_i - start_i) / float(SAMPLE_RATE)
            result = self._decode_chunk(chunk, language=language)
            text = (getattr(result, "text", "") or "").strip()
            if not text:
                continue
            full_text = _append_dedup_words(full_text, text)

            if timestamps:
                tokens = list(getattr(result, "tokens", None) or ())
                raw_ts = list(getattr(result, "timestamps", None) or ())
                grouped = group_token_timestamps(
                    tokens,
                    raw_ts,
                    chunk_dur,
                    offset_sec=offset_sec,
                )
                if grouped:
                    segments.extend(grouped)
                else:
                    segments.append(
                        (round(offset_sec, 3), round(offset_sec + chunk_dur, 3), text)
                    )

        if progress_callback:
            progress_callback(100, "Tamamlandı", "")
        return full_text.strip(), segments, round(duration_sec, 3)
