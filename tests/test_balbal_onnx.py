"""Unit tests for pure Windows ONNX Runtime Balbal STT inference."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import balbal_onnx  # noqa: E402
from stt_engine import STTEngine  # noqa: E402


class BalbalOnnxTests(unittest.TestCase):
    def test_find_balbal_onnx_prefers_plain_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mem-efficient" / "onnx").mkdir(parents=True)
            fast = root / "mem-efficient" / "onnx" / "model.onnx"
            plain = root / "mem-efficient" / "onnx" / "model-plain.onnx"
            fast.write_bytes(b"f")
            plain.write_bytes(b"p")
            self.assertEqual(balbal_onnx.find_balbal_onnx(root), plain)

    def test_load_vocab_parses_sentencepiece_tsv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tokenizer").mkdir()
            (root / "tokenizer" / "tokenizer.vocab").write_text(
                "<unk>\t0.0\n\u2581merhaba\t-1.2\n\u2581dünya\t-1.5\n.\t-2.0\n",
                encoding="utf-8",
            )
            vocab = balbal_onnx.load_vocab(root)
            self.assertEqual(vocab, ["<unk>", "\u2581merhaba", "\u2581dünya", "."])

    def test_ctc_greedy_decode_collapses_repeats_and_blanks(self):
        vocab = ["<unk>", "\u2581merhaba", "\u2581dünya", "."]
        blank = len(vocab)
        # Sequence: blank, merhaba, merhaba, blank, dünya, dünya, ., blank
        seq = [blank, 1, 1, blank, 2, 2, 3, blank]
        lp = np.full((len(seq), len(vocab) + 1), -10.0, dtype=np.float32)
        for i, tok in enumerate(seq):
            lp[i, tok] = 0.0
        text, segments = balbal_onnx.ctc_greedy_decode(lp, vocab)
        self.assertEqual(text, "merhaba dünya.")
        self.assertEqual(len(segments), 1)
        self.assertAlmostEqual(segments[0][0], 0.04, places=2)

    def test_stt_engine_routes_balbal_manas_to_onnx_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "test.wav"
            audio.write_bytes(b"wav")
            weights = root / "balbal_manas"
            weights.mkdir()

            fake_engine = MagicMock()
            fake_engine.load.return_value = fake_engine
            fake_engine.transcribe.return_value = ("Merhaba dünya.", [], 1.5)

            with patch("stt_engine._stt_weights_dir", return_value=weights), \
                 patch.object(balbal_onnx, "BalbalOnnxEngine", return_value=fake_engine):
                res = STTEngine("balbal_v2_manas").transcribe(str(audio), language="tr")

            self.assertEqual(res.text, "Merhaba dünya.")
            self.assertEqual(res.engine_key, "balbal_v2_manas")
            self.assertAlmostEqual(res.duration_sec, 1.5)
            fake_engine.load.assert_called_once()
            fake_engine.transcribe.assert_called_once()


if __name__ == "__main__":
    unittest.main()
