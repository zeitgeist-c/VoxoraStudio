"""Regression tests for Stage 1 bug fixes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class FrozenUpdaterRootTests(unittest.TestCase):
    def test_updater_roots_use_executable_dir_when_frozen(self):
        from app import paths, updater

        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / "VoxoraStudio"
            internal_dir = exe_dir / "_internal"
            internal_dir.mkdir(parents=True)
            fake_exe = exe_dir / "VoxoraStudio.exe"
            fake_exe.write_bytes(b"exe")

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(internal_dir), create=True), \
                 mock.patch.object(sys, "executable", str(fake_exe)):
                self.assertEqual(paths.package_root(), internal_dir)
                self.assertEqual(paths.executable_dir(), exe_dir.resolve())
                self.assertEqual(updater.package_root(), exe_dir.resolve())
                self.assertEqual(updater.install_root(), exe_dir.resolve())


class NonAsciiDeltaWorkerTests(unittest.TestCase):
    def test_write_delta_worker_handles_non_ascii_temp_path(self):
        from app import updater

        with tempfile.TemporaryDirectory() as tmp:
            non_ascii_dir = Path(tmp) / "Ömer_Şahin"
            non_ascii_dir.mkdir()
            payload = {
                "staged": str(non_ascii_dir / "staged"),
                "target": str(non_ascii_dir / "app"),
                "files": [{"path": "a.dll", "sha256": "abc"}],
                "removed": [],
            }
            with mock.patch.object(updater.tempfile, "gettempdir", return_value=str(non_ascii_dir)):
                bat = updater.write_delta_worker(
                    payload,
                    non_ascii_dir / "pending_delta.json",
                    non_ascii_dir / "result.json",
                    non_ascii_dir / "app" / "VoxoraStudio.exe",
                    1234,
                )
            self.assertIsNotNone(bat)
            self.assertTrue(bat.is_file())
            bat_text = bat.read_text(encoding="utf-8")
            self.assertIn("chcp 65001", bat_text)
            self.assertIn("Ömer_Şahin", bat_text)
            ps1 = non_ascii_dir / "voxora-delta-1234.ps1"
            self.assertTrue(ps1.is_file())
            raw = ps1.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "PS1 must be UTF-8 with BOM")


class ApplyDeltaSecurityTests(unittest.TestCase):
    def test_removed_traversal_writes_error_json(self):
        from app.tools import apply_delta

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staged = root / "staged"
            target = root / "target"
            staged.mkdir()
            target.mkdir()
            outside = root / "secret.txt"
            outside.write_text("keep", encoding="utf-8")
            (staged / "manifest.json").write_text(
                json.dumps({"files": [], "removed": ["../secret.txt"]}),
                encoding="utf-8",
            )
            result = root / "result.json"
            rc = apply_delta.main(["apply_delta", str(staged), str(target), str(result)])
            self.assertEqual(rc, 1)
            self.assertTrue(outside.is_file())
            data = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(data["ok"])
            self.assertIn("hedef dışı", data["error"])

    def test_missing_source_writes_error_json(self):
        from app.tools import apply_delta

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staged = root / "staged"
            target = root / "target"
            staged.mkdir()
            target.mkdir()
            (staged / "manifest.json").write_text(
                json.dumps({"files": [{"path": "missing.bin"}], "removed": []}),
                encoding="utf-8",
            )
            result = root / "result.json"
            rc = apply_delta.main(["apply_delta", str(staged), str(target), str(result)])
            self.assertEqual(rc, 1)
            data = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(data["ok"])
            self.assertIn("kaynak eksik", data["error"])


class LegacyMigrationOutputsTests(unittest.TestCase):
    def test_outputs_copied_even_after_ensure_user_dirs(self):
        from app import paths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "localappdata"
            legacy_pkg = root / "Downloads" / "VoxoraStudio-0.5.0"
            legacy_state = legacy_pkg / "_internal" / "state"
            legacy_out = legacy_pkg / "_internal" / "outputs"
            legacy_state.mkdir(parents=True)
            legacy_out.mkdir(parents=True)
            (legacy_out / "sample.wav").write_bytes(b"RIFFdata")
            (legacy_state / "settings.json").write_text(
                json.dumps({"output_dir": str(legacy_out)}),
                encoding="utf-8",
            )

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.dict("os.environ", {"LOCALAPPDATA": str(local)}, clear=False), \
                 mock.patch.object(paths, "legacy_portable_packages", return_value=[legacy_pkg]):
                paths.ensure_user_dirs()
                self.assertTrue((local / "VoxoraStudio" / "outputs").is_dir())
                note = paths.migrate_legacy_state()
                self.assertTrue(note)
                self.assertTrue((local / "VoxoraStudio" / "outputs" / "sample.wav").is_file())


class WorkersAndOptionsFixTests(unittest.TestCase):
    def test_tqdm_bridge_reports_latest_progress_not_first(self):
        from app.workers import TqdmProgressBridge

        emitted = []

        class _Emitter:
            def emit(self, *args):
                emitted.append(args[2])  # percent

        bridge = TqdmProgressBridge(_Emitter(), 1, 1)
        bridge.write(" 10%|#         | 1/10 [00:01<00:09, 1.00it/s]\r")
        bridge.write(" 50%|#####     | 5/10 [00:05<00:05, 1.00it/s]\r")
        self.assertEqual(emitted, [10, 50])

    def test_startup_command_returns_empty_when_entry_point_missing(self):
        from app_options import startup_command

        with mock.patch.object(sys, "frozen", False, create=True):
            cmd = startup_command(entry_point=r"C:\nonexistent\definitely_missing.py")
        self.assertEqual(cmd, "")

    def test_autostart_does_not_persist_setting_when_registry_fails(self):
        from app_options import AutostartController, SETTING_AUTOSTART

        store = {}
        ctrl = AutostartController(
            "VoxoraTest",
            get_setting=lambda k, d=None: store.get(k, d),
            set_setting=lambda k, v: store.__setitem__(k, v),
            exe_path=r"C:\VoxoraStudio\VoxoraStudio.exe",
        )
        with mock.patch.object(ctrl, "_write_registry", return_value=False), \
             mock.patch.object(ctrl, "_read_registry", return_value=None):
            ok = ctrl.set_enabled(True)
        self.assertFalse(ok)
        self.assertNotIn(SETTING_AUTOSTART, store)


class MiscellaneousFixTests(unittest.TestCase):
    def test_save_json_creates_parent_directory(self):
        import app_state

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "sub" / "data.json"
            app_state.save_json(target, {"ok": True})
            self.assertTrue(target.is_file())

    def test_ema_chunk_text_handles_zero_speed(self):
        from app.ema_onnx import chunk_text

        pieces = chunk_text("Merhaba dünya. Nasılsınız?", speed=0.0)
        self.assertTrue(pieces)

    def test_voxcpm_preserves_default_cfg_value(self):
        from app.voxcpm_engine import VoxCpmAdapter

        adapter = VoxCpmAdapter(cfg_value=2.0)
        captured = {}

        class _FakeModel:
            class tts_model:
                sample_rate = 44100

            def generate(self, text, **kwargs):
                captured.update(kwargs)
                return [0.0, 0.1]

        adapter._model = _FakeModel()
        adapter.synthesize("hello", cfg_weight=0.5)
        self.assertEqual(captured["cfg_value"], 2.0)


if __name__ == "__main__":
    unittest.main()
