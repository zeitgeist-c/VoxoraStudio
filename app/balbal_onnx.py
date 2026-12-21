"""Pure Windows-native ONNX Runtime inference for balbal-v2 and balbal-v2-manas.

Uses ONLY ``onnxruntime``, ``numpy``, and bundled ``ffmpeg.exe`` — no Linux-only
custom kernels, no KenLM native build, and no PyTorch/scipy required.
Runs the standard-operator ``model-plain.onnx`` graph shipped by the official
``erayyapagci/balbal-v2`` and ``erayyapagci/balbal-v2-manas`` repositories.
"""
from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from pathlib import Path

import numpy as np

from audio_compressor import _ffmpeg_path, _no_window_flags

log = logging.getLogger(__name__)

__all__ = [
    "SAMPLE_RATE",
    "FRAME_SECONDS",
    "find_balbal_onnx",
    "load_vocab",
    "decode_audio_16k_mono",
    "ctc_greedy_decode",
    "BalbalOnnxEngine",
]

SAMPLE_RATE = 16_000
FRAME_SECONDS = 0.04  # 4x subsampling on 10 ms mel frames
MIN_SAMPLES = 4_000
WINDOW_SECONDS = 30.0
OVERLAP_SECONDS = 10.0


def find_balbal_onnx(model_dir: Path) -> Path:
    """Locate the standard-operator ONNX graph inside a Balbal model directory."""
    root = Path(model_dir)
    candidates = (
        root / "mem-efficient" / "onnx" / "model-plain.onnx",
        root / "onnx" / "model-plain.onnx",
        root / "model-plain.onnx",
        root / "mem-efficient" / "onnx" / "model.onnx",
        root / "onnx" / "model.onnx",
        root / "model.onnx",
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        f"Balbal ONNX model dosyası bulunamadı: {root}"
    )


def load_vocab(model_dir: Path) -> list[str]:
    """Load SentencePiece vocabulary tokens in index order."""
    root = Path(model_dir)
    vocab_tsv = root / "tokenizer" / "tokenizer.vocab"
    if vocab_tsv.is_file():
        pieces: list[str] = []
        for line in vocab_tsv.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line:
                continue
            pieces.append(line.split("\t", 1)[0])
        if pieces:
            return pieces

    vocab_txt = root / "tokenizer" / "vocab.txt"
    if vocab_txt.is_file():
        pieces = [
            line.rstrip("\r\n")
            for line in vocab_txt.read_text(encoding="utf-8", errors="replace").splitlines()
        ]
        if pieces:
            return pieces

    raise FileNotFoundError(
        f"Balbal sözlük dosyası (tokenizer/tokenizer.vocab) bulunamadı: {root}"
    )


def decode_audio_16k_mono(audio_path: Path) -> np.ndarray:
    """Decode any audio/video file to 16 kHz mono float32 waveform via bundled FFmpeg."""
    src = Path(audio_path)
    if not src.is_file():
        raise FileNotFoundError(f"Ses dosyası bulunamadı: {src}")
    cmd = [
        _ffmpeg_path(),
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-i", str(src),
        "-map", "0:a:0",
        "-vn",
        "-ac", "1",
        "-ar", str(SAMPLE_RATE),
        "-f", "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=600,
        creationflags=_no_window_flags(),
    )
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Ses dosyası çözülemedi (FFmpeg): {err or proc.returncode}")
    if not proc.stdout:
        raise RuntimeError("Ses dosyasında çözülebilir ses akışı bulunamadı.")
    wave = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    if wave.size == 0 or not np.isfinite(wave).all():
        raise RuntimeError("Ses verisi boş veya bozuk.")
    return wave


def _clean_piece(piece: str) -> str:
    if piece in ("<unk>", "<s>", "</s>", "<pad>"):
        return ""
    return piece.replace("\u2581", " ")


def ctc_greedy_decode(
    log_probs: np.ndarray,
    vocab: list[str],
    *,
    frame_sec: float = FRAME_SECONDS,
) -> tuple[str, list[tuple[float, float, str]]]:
    """Decode ``[frames, V + 1]`` CTC log-probabilities using greedy collapse.

    Returns ``(full_text, segments)`` where each segment is ``(start_s, end_s, text)``.
    """
    arr = np.asarray(log_probs)
    if arr.ndim == 3:
        arr = arr[0]
    if arr.ndim != 2 or arr.shape[0] == 0:
        return "", []

    blank_id = arr.shape[1] - 1
    ids = np.argmax(arr, axis=-1)

    events: list[tuple[int, str]] = []
    prev_id = -1
    for frame_idx, raw_id in enumerate(ids.tolist()):
        if raw_id == prev_id:
            continue
        prev_id = raw_id
        if raw_id == blank_id or raw_id >= len(vocab):
            continue
        piece = _clean_piece(vocab[raw_id])
        if piece:
            events.append((frame_idx, piece))

    if not events:
        return "", []

    # Build full text and lightweight pause/punctuation segments
    segments: list[tuple[float, float, str]] = []
    seg_pieces: list[str] = []
    seg_start = events[0][0]
    last_frame = events[0][0]

    for frame_idx, piece in events:
        gap_frames = frame_idx - last_frame
        if seg_pieces and (gap_frames >= 25):  # >= 1.0 s pause
            txt = "".join(seg_pieces).strip()
            if txt:
                segments.append((seg_start * frame_sec, (last_frame + 1) * frame_sec, txt))
            seg_pieces = []
            seg_start = frame_idx
        seg_pieces.append(piece)
        last_frame = frame_idx
        if piece.rstrip().endswith((".", "!", "?")):
            txt = "".join(seg_pieces).strip()
            if txt:
                segments.append((seg_start * frame_sec, (last_frame + 1) * frame_sec, txt))
            seg_pieces = []
            seg_start = frame_idx + 1

    if seg_pieces:
        txt = "".join(seg_pieces).strip()
        if txt:
            segments.append((seg_start * frame_sec, (last_frame + 1) * frame_sec, txt))

    full_text = " ".join(s[2] for s in segments).strip() if segments else "".join(p for _, p in events).strip()
    return full_text, segments


class BalbalOnnxEngine:
    """CPU ONNX Runtime wrapper for Balbal v2 and Balbal v2 Manas."""

    def __init__(
        self,
        model_dir: str | Path,
        *,
        status_callback: Callable[[str], None] | None = None,
        threads: int = 0,
    ):
        self.model_dir = Path(model_dir)
        self._status_callback = status_callback
        self._threads = int(threads or 0)
        self._session = None
        self._input_name = "audio"
        self.vocab: list[str] = []

    def _status(self, message: str) -> None:
        log.info(message)
        if self._status_callback:
            self._status_callback(message)

    def load(self) -> "BalbalOnnxEngine":
        if self._session is not None:
            return self
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "onnxruntime kütüphanesi kurulu değil. Balbal ONNX motoru çalıştırılamıyor."
            ) from exc

        onnx_path = find_balbal_onnx(self.model_dir)
        self.vocab = load_vocab(self.model_dir)

        opts = ort.SessionOptions()
        if self._threads > 0:
            opts.intra_op_num_threads = self._threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.enable_mem_pattern = False

        from app import hardware

        providers = hardware.preferred_onnx_providers(allow_directml=True)
        self._status(f"Balbal ONNX modeli yükleniyor ({onnx_path.name})…")
        session = None
        active_provider = "CPUExecutionProvider"
        for provider in providers:
            try:
                session = ort.InferenceSession(str(onnx_path), opts, providers=[provider])
                active_provider = provider
                break
            except Exception as exc:
                log.warning("Balbal ONNX provider %s başlatılamadı, sonraki deneniyor: %s", provider, exc)
        if session is None:
            session = ort.InferenceSession(str(onnx_path), opts, providers=["CPUExecutionProvider"])
            active_provider = "CPUExecutionProvider"
        self._session = session
        self.active_provider = active_provider
        self._status(f"Balbal ONNX hazır ({active_provider.replace('ExecutionProvider', '')}).")
        inputs = self._session.get_inputs()
        if inputs:
            self._input_name = inputs[0].name
        return self

    def _forward(self, wave: np.ndarray) -> np.ndarray:
        assert self._session is not None
        chunk = np.ascontiguousarray(wave, dtype=np.float32)
        if chunk.size < MIN_SAMPLES:
            chunk = np.pad(chunk, (0, MIN_SAMPLES - chunk.size))
        outputs = self._session.run(None, {self._input_name: chunk[None]})
        lp = np.asarray(outputs[0])
        if lp.ndim == 3:
            lp = lp[0]
        return lp

    def transcribe(
        self,
        audio_path: str | Path,
        *,
        timestamps: bool = False,
        progress_callback=None,
        should_stop=None,
    ) -> tuple[str, list[tuple[float, float, str]], float]:
        """Transcribe ``audio_path`` and return ``(text, segments, duration_sec)``."""
        if self._session is None:
            self.load()
        if progress_callback:
            progress_callback(10, "Ses hazırlanıyor", "16 kHz mono dönüşüm…")
        self._status("Ses dosyası hazırlanıyor (16 kHz)…")
        wave = decode_audio_16k_mono(Path(audio_path))
        duration_sec = float(wave.size) / float(SAMPLE_RATE)

        win_samples = int(WINDOW_SECONDS * SAMPLE_RATE)
        ovl_samples = int(OVERLAP_SECONDS * SAMPLE_RATE)
        step_samples = max(1, win_samples - ovl_samples)
        trim_frames = int(round((OVERLAP_SECONDS / 2.0) / FRAME_SECONDS))

        self._status("Ses dosyası yazıya çevriliyor…")
        if wave.size <= win_samples:
            if should_stop and should_stop():
                raise RuntimeError("CANCELLED")
            if progress_callback:
                progress_callback(30, "Yazıya çevriliyor", f"0/{duration_sec:.1f} sn")
            merged_lp = self._forward(wave)
        else:
            pieces: list[np.ndarray] = []
            start = 0
            idx = 0
            total_windows = max(1, (max(0, wave.size - win_samples) + step_samples - 1) // step_samples + 1)
            while start < wave.size:
                if should_stop and should_stop():
                    raise RuntimeError("CANCELLED")
                end = min(wave.size, start + win_samples)
                pct = int(15 + 80 * min(1.0, float(idx) / float(total_windows)))
                if progress_callback:
                    progress_callback(pct, "Yazıya çevriliyor", f"Parça {idx + 1}/{total_windows}")
                lp = self._forward(wave[start:end])
                left = trim_frames if idx > 0 else 0
                right = (lp.shape[0] - trim_frames) if end < wave.size else lp.shape[0]
                if right > left:
                    pieces.append(lp[left:right])
                if end >= wave.size:
                    break
                start += step_samples
                idx += 1
            merged_lp = np.concatenate(pieces, axis=0) if pieces else self._forward(wave[:win_samples])

        if progress_callback:
            progress_callback(96, "Metin birleştiriliyor", "")
        text, segments = ctc_greedy_decode(merged_lp, self.vocab)
        if progress_callback:
            progress_callback(100, "Tamamlandı", "")
        return text, (segments if timestamps else []), duration_sec
