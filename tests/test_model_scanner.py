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
        wt_state = model_manager.stt_state_for("whisper_turbo")
        self.assertTrue(wt_state.weights_ok)
        self.assertEqual(wt_state.linked_path, str(linked_stt))
        # faster_whisper isn't installed in this venv, so runtime_ok honestly reports False
        self.assertEqual(wt_state.installed, wt_state.runtime_ok)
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

    def test_list_pc_drives_returns_existing_drives(self):
        drives = model_scanner.list_pc_drives()
        self.assertGreaterEqual(len(drives), 1)
        for path, kind in drives:
            self.assertTrue(path.is_dir())
            self.assertIn(kind, ("fixed", "removable"))

    def test_detects_renamed_whisper_turbo_via_architectural_fingerprint(self):
        renamed = self.root / "random_backup_xyz" / "my_stt_blob"
        renamed.mkdir(parents=True)
        (renamed / "model.bin").write_bytes(b"weights")
        (renamed / "tokenizer.json").write_text("{}", encoding="utf-8")
        # 4-decoder-layer alignment heads (max layer index 3) + 128 mel bins = Whisper large-v3-turbo signature
        (renamed / "config.json").write_text(
            json.dumps({
                "num_mel_bins": 128,
                "alignment_heads": [[1, 0], [2, 1], [3, 4]],
            }),
            encoding="utf-8",
        )
        found = model_scanner.scan_for_models([self.root])
        self.assertTrue(any(m.engine_key == "whisper_turbo" and m.path == renamed.resolve() for m in found))

    def test_detects_renamed_qwen3_and_deep_appdata_models(self):
        deep = self.root / "AppData" / "Local" / "SomeAIApp" / "d1" / "d2" / "d3" / "d4" / "d5" / "d6" / "d7" / "renamed_m"
        deep.mkdir(parents=True)
        (deep / "weights.safetensors").write_bytes(b"w")
        (deep / "config.json").write_text(json.dumps({"model_type": "qwen3_asr"}), encoding="utf-8")

        live_hits: list = []
        found = model_scanner.scan_for_models([self.root], max_depth=16, on_found=live_hits.append)
        self.assertTrue(any(m.engine_key == "qwen3_asr" and m.path == deep.resolve() for m in found))
        self.assertEqual(len(live_hits), len(found))

    def test_detects_renamed_chatterbox_folder(self):
        renamed_cb = self.root / "some_other_program" / "voice_weights"
        _make_chatterbox(renamed_cb)
        found = model_scanner.scan_for_models([self.root])
        self.assertTrue(any(m.engine_key == "chatterbox" and m.path == renamed_cb.resolve() for m in found))

    def test_detects_sherpa_onnx_layouts_for_qwen3_and_cohere(self):
        qw_dir = self.root / "custom_qwen_onnx"
        qw_dir.mkdir(parents=True)
        for f in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx"):
            (qw_dir / f).write_bytes(b"x")

        coh_dir = self.root / "cohere-transcribe-14-lang-int8"
        coh_dir.mkdir(parents=True)
        for f in ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt"):
            (coh_dir / f).write_bytes(b"x")

        found = model_scanner.scan_for_models([self.root])
        hits = {(m.engine_key, m.path) for m in found}
        self.assertIn(("qwen3_asr", qw_dir.resolve()), hits)
        self.assertIn(("cohere_transcribe", coh_dir.resolve()), hits)

    def test_distinguishes_voxcpm2_and_trendyol_tts(self):
        vox = self.root / "models_a" / "VoxCPM2"
        vox.mkdir(parents=True)
        for f in ("config.json", "model.safetensors", "audiovae.pth"):
            (vox / f).write_bytes(b"v")

        ty = self.root / "models_b" / "Trendyol-TTS"
        ty.mkdir(parents=True)
        for f in ("config.json", "model.safetensors", "audiovae.pth"):
            (ty / f).write_bytes(b"t")

        ty_renamed = self.root / "models_c" / "renamed_tr_voice"
        ty_renamed.mkdir(parents=True)
        for f in ("config.json", "model.safetensors", "audiovae.pth", "merge_manifest.json"):
            (ty_renamed / f).write_bytes(b"t")

        found = model_scanner.scan_for_models([self.root])
        hits = {(m.category, m.engine_key, m.path) for m in found}
        self.assertIn(("tts", "voxcpm2", vox.resolve()), hits)
        self.assertIn(("tts", "trendyol_tts", ty.resolve()), hits)
        self.assertIn(("tts", "trendyol_tts", ty_renamed.resolve()), hits)
        self.assertFalse(any(m.engine_key == "voxcpm2" and m.path == ty.resolve() for m in found))
        self.assertFalse(any(m.engine_key == "trendyol_tts" and m.path == vox.resolve() for m in found))

    def test_config_json_only_folders_do_not_trigger_match(self):
        for i in range(20):
            junk = self.root / f"app_{i}"
            junk.mkdir()
            (junk / "config.json").write_text('{"foo": "bar"}', encoding="utf-8")
        # Ensure real model inside another branch is still found
        cb = _make_chatterbox(self.root / "branch_cb" / "cb")
        found = model_scanner.scan_for_models([self.root])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].engine_key, "chatterbox")
        self.assertEqual(found[0].path, cb.resolve())

    def test_parallel_scan_finds_models_across_many_branches(self):
        cb = _make_chatterbox(self.root / "b1" / "cb")
        wt = _make_whisper_turbo(self.root / "b2" / "whisper-turbo")
        balbal = self.root / "b3" / "balbal-v2"
        (balbal / "onnx").mkdir(parents=True)
        (balbal / "onnx" / "model.onnx").write_bytes(b"x")
        (balbal / "lm").mkdir()
        (balbal / "lm" / "model.binary").write_bytes(b"x")
        deep = self.root / "AppData" / "Local" / "SomeAIApp" / "d1" / "d2" / "d3" / "tr_model"
        deep.mkdir(parents=True)
        for f in ("config.json", "model.safetensors", "audiovae.pth", "merge_manifest.json"):
            (deep / f).write_bytes(b"t")

        found = model_scanner.scan_for_models([self.root], max_depth=16)
        hits = {(m.engine_key, m.path) for m in found}
        self.assertIn(("chatterbox", cb.resolve()), hits)
        self.assertIn(("whisper_turbo", wt.resolve()), hits)
        self.assertIn(("balbal_v2", balbal.resolve()), hits)
        self.assertIn(("trendyol_tts", deep.resolve()), hits)


if __name__ == "__main__":
    unittest.main()
