"""Tests for local model discovery and safe external path linking."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import model_manager, model_scanner  # noqa: E402
import app_state  # noqa: E402


def _make_whisper_turbo(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    (target / "model.bin").write_bytes(b"weights")
    (target / "config.json").write_text(json.dumps({"model_type": "whisper"}), encoding="utf-8")
    (target / "tokenizer.json").write_text("{}", encoding="utf-8")
    return target


def _make_chatterbox(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    for name in ("ve.pt", "t3_mtl23ls_v3.safetensors", "s3gen_v3.pt", "conds.pt"):
        (target / name).write_bytes(b"x")
    return target


class ModelScannerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._settings: dict = {}
        self._load_patch = patch.object(app_state, "load_settings", side_effect=lambda: dict(self._settings))
        self._save_patch = patch.object(app_state, "save_settings", side_effect=self._save_settings)
        self._load_patch.start()
        self._save_patch.start()

    def tearDown(self):
        self._load_patch.stop()
        self._save_patch.stop()
        self._tmp.cleanup()

    def _save_settings(self, data: dict) -> None:
        self._settings = dict(data)

    def test_discovers_plain_and_hf_cache_layouts(self):
        cb_dir = _make_chatterbox(self.root / "MyDownloads" / "chatterbox")
        hf_snap = _make_whisper_turbo(
            self.root / "hf_cache" / "models--deepdml--faster-whisper-large-v3-turbo-ct2" / "snapshots" / "deadbeef"
        )
        # Unrelated folder that should NOT match whisper_turbo
        fake_dir = self.root / "unrelated_model"
        fake_dir.mkdir()
        (fake_dir / "model.bin").write_bytes(b"x")
        (fake_dir / "config.json").write_text(json.dumps({"model_type": "bert"}), encoding="utf-8")
        (fake_dir / "tokenizer.json").write_text("{}", encoding="utf-8")

        found = model_scanner.scan_for_models([self.root])
        hits = {(m.category, m.engine_key, m.path) for m in found}
        self.assertIn(("tts", "chatterbox", cb_dir.resolve()), hits)
        self.assertIn(("stt", "whisper_turbo", hf_snap.resolve()), hits)
        self.assertEqual(len(found), 2)

    def test_rejects_false_positive_balbal_manas_confusion(self):
        balbal = self.root / "balbal-v2"
        (balbal / "onnx").mkdir(parents=True)
        (balbal / "onnx" / "model.onnx").write_bytes(b"x")
        (balbal / "lm").mkdir()
        (balbal / "lm" / "model.binary").write_bytes(b"x")

        manas = self.root / "balbal-v2-manas"
        (manas / "mem-efficient" / "onnx").mkdir(parents=True)
        (manas / "mem-efficient" / "onnx" / "model.onnx").write_bytes(b"x")

        self.assertTrue(model_scanner.matches_model_dir("stt", "balbal_v2", balbal))
        self.assertFalse(model_scanner.matches_model_dir("stt", "balbal_v2_manas", balbal))
        self.assertTrue(model_scanner.matches_model_dir("stt", "balbal_v2_manas", manas))
        self.assertFalse(model_scanner.matches_model_dir("stt", "balbal_v2", manas))

    def test_link_resolves_weights_dir_and_remove_never_deletes_external_files(self):
        ext_stt = _make_whisper_turbo(self.root / "external" / "whisper-large-v3-turbo-ct2")
        ext_tts = _make_chatterbox(self.root / "external" / "chatterbox")

        linked_stt = model_manager.link_local_model("stt", "whisper_turbo", ext_stt)
        linked_tts = model_manager.link_local_model("tts", "chatterbox", ext_tts)

        self.assertEqual(model_manager.stt_weights_dir("whisper_turbo"), linked_stt)
        self.assertEqual(model_manager.weights_dir("chatterbox"), linked_tts)
        self.assertTrue(model_manager.stt_state_for("whisper_turbo").installed)
        self.assertEqual(model_manager.stt_state_for("whisper_turbo").linked_path, str(linked_stt))
        self.assertEqual(model_manager.state_for("chatterbox").linked_path, str(linked_tts))

        # Unlinking via remove_* MUST keep external files intact!
        model_manager.remove_stt_engine("whisper_turbo")
        model_manager.remove_engine("chatterbox", remove_weights=True)

        self.assertFalse(model_manager.is_linked("stt", "whisper_turbo"))
        self.assertFalse(model_manager.is_linked("tts", "chatterbox"))
        self.assertTrue((ext_stt / "model.bin").is_file())
        self.assertTrue((ext_tts / "ve.pt").is_file())

    def test_link_rejects_invalid_folder(self):
        bad = self.root / "empty_folder"
        bad.mkdir()
        with self.assertRaises(ValueError):
            model_manager.link_local_model("stt", "whisper_turbo", bad)


if __name__ == "__main__":
    unittest.main()
