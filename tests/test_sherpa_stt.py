"""Unit tests for offline Sherpa-ONNX STT runner and STTEngine routing."""
from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import sherpa_stt, stt_engines  # noqa: E402
from stt_engine import STTEngine  # noqa: E402


class _FakeStream:
    def __init__(self, text: str, tokens: list[str] | None = None, timestamps: list[float] | None = None):
        self.options: dict[str, str] = {}
        self.waveform = None
        self.result = types.SimpleNamespace(
            text=text,
            tokens=tokens or [],
            timestamps=timestamps or [],
        )

    def set_option(self, key: str, value: str) -> None:
        self.options[key] = value

    def accept_waveform(self, sample_rate: int, samples: np.ndarray) -> None:
        self.waveform = (sample_rate, samples)


class _FakeRecognizer:
    def __init__(self, text: str, tokens: list[str] | None = None, timestamps: list[float] | None = None):
        self._text = text
        self._tokens = tokens or []
        self._timestamps = timestamps or []
        self.streams: list[_FakeStream] = []

    def create_stream(self) -> _FakeStream:
        s = _FakeStream(self._text, self._tokens, self._timestamps)
        self.streams.append(s)
        return s

    def decode_stream(self, stream: _FakeStream) -> None:
        assert stream.waveform is not None


class SherpaSttTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.audio = self.root / "sample.wav"
        self.audio.write_bytes(b"fake")

    def tearDown(self):
        self._tmp.cleanup()

    def test_all_seven_runtimes_available(self):
        for spec in stt_engines.ordered():
            ok, msg = stt_engines.runtime_available(spec)
            self.assertTrue(ok, f"{spec.key}: {msg}")

    def test_group_token_timestamps_splits_sentences_and_pauses(self):
        tokens = ["▁Hello", "▁world", ".", "▁Second", "▁line", "."]
        timestamps = [0.0, 0.4, 0.9, 2.5, 2.9, 3.3]
        segs = sherpa_stt.group_token_timestamps(tokens, timestamps, 4.0)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0][2], "Hello world.")
        self.assertEqual(segs[1][2], "Second line.")
        self.assertLessEqual(segs[0][0], segs[0][1])
        self.assertLessEqual(segs[1][0], segs[1][1])

    def test_missing_weights_raises_clear_error(self):
        empty = self.root / "empty_model"
        empty.mkdir()
        eng = sherpa_stt.SherpaSttEngine("parakeet_v2", empty)
        with self.assertRaises(FileNotFoundError) as ctx:
            eng.load()
        self.assertIn("encoder.int8.onnx", str(ctx.exception))

    def test_dispatch_parakeet_cohere_qwen3_and_whisper(self):
        calls: dict[str, dict] = {}

        def _fake_transducer(**kwargs):
            calls["transducer"] = kwargs
            return _FakeRecognizer(
                "Hello world.",
                tokens=["▁Hello", "▁world", "."],
                timestamps=[0.1, 0.5, 0.9],
            )

        def _fake_cohere(**kwargs):
            calls["cohere"] = kwargs
            return _FakeRecognizer("Guten Tag.")

        def _fake_qwen3(**kwargs):
            calls["qwen3"] = kwargs
            return _FakeRecognizer("Merhaba dünya.")

        fake_sherpa_mod = types.SimpleNamespace(
            OfflineRecognizer=types.SimpleNamespace(
                from_transducer=_fake_transducer,
                from_cohere_transcribe=_fake_cohere,
                from_qwen3_asr=_fake_qwen3,
            )
        )

        # Parakeet v2
        p2 = self.root / "parakeet_v2"
        p2.mkdir()
        for f in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"):
            (p2 / f).write_bytes(b"x")

        # Parakeet v3
        p3 = self.root / "parakeet_v3"
        p3.mkdir()
        for f in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"):
            (p3 / f).write_bytes(b"x")

        # Cohere Transcribe
        coh = self.root / "cohere"
        coh.mkdir()
        for f in ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt"):
            (coh / f).write_bytes(b"x")

        # Qwen3-ASR
        qw = self.root / "qwen3"
        (qw / "tokenizer").mkdir(parents=True)
        for f in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx"):
            (qw / f).write_bytes(b"x")
        for f in ("vocab.json", "merges.txt", "tokenizer_config.json"):
            (qw / "tokenizer" / f).write_text("{}", encoding="utf-8")

        fake_wave = np.zeros(16_000 * 2, dtype=np.float32)

        def _weights(key: str) -> Path:
            return {
                "parakeet_v2": p2,
                "parakeet_v3": p3,
                "cohere_transcribe": coh,
                "qwen3_asr": qw,
                "whisper_turbo": self.root / "whisper",
            }[key]

        with (
            patch.dict(sys.modules, {"sherpa_onnx": fake_sherpa_mod}),
            patch.object(sherpa_stt, "decode_audio_16k_mono", return_value=fake_wave),
            patch("stt_engine._stt_weights_dir", side_effect=_weights),
        ):
            r_p2 = STTEngine("parakeet_v2").transcribe(str(self.audio), timestamps=True)
            self.assertEqual(r_p2.text, "Hello world.")
            self.assertEqual(len(r_p2.segments), 1)
            self.assertEqual(calls["transducer"]["model_type"], "nemo_transducer")
            self.assertEqual(calls["transducer"]["feature_dim"], 128)

            r_p3 = STTEngine("parakeet_v3").transcribe(str(self.audio), timestamps=True)
            self.assertEqual(r_p3.text, "Hello world.")

            r_coh = STTEngine("cohere_transcribe").transcribe(str(self.audio), language="de", timestamps=True)
            self.assertEqual(r_coh.text, "Guten Tag.")
            self.assertEqual(calls["cohere"]["language"], "de")

            r_qw = STTEngine("qwen3_asr").transcribe(str(self.audio), language="tr", timestamps=True)
            self.assertEqual(r_qw.text, "Merhaba dünya.")
            self.assertEqual(calls["qwen3"]["tokenizer"], str(qw / "tokenizer"))
            self.assertEqual(calls["qwen3"]["feature_dim"], 128)

        # Whisper large-v3-turbo dispatch via faster_whisper
        class _FakeWhisperModel:
            def __init__(self, model_ref, device="cpu", compute_type="int8"):
                calls["whisper"] = {"model_ref": model_ref, "device": device, "compute_type": compute_type}

            def transcribe(self, path, language=None):
                seg = types.SimpleNamespace(start=0.0, end=1.5, text="Test whisper")
                info = types.SimpleNamespace(language=language or "tr", duration=1.5)
                return [seg], info

        fake_fw = types.SimpleNamespace(WhisperModel=_FakeWhisperModel)
        with (
            patch.dict(sys.modules, {"faster_whisper": fake_fw}),
            patch("stt_engine._stt_weights_dir", return_value=self.root / "whisper"),
        ):
            r_wt = STTEngine("whisper_turbo").transcribe(str(self.audio), language="tr", timestamps=True)
            self.assertEqual(r_wt.text, "Test whisper")
            self.assertEqual(len(r_wt.segments), 1)
            self.assertEqual(calls["whisper"]["device"], "cpu")
            self.assertEqual(calls["whisper"]["compute_type"], "int8")


if __name__ == "__main__":
    unittest.main()
