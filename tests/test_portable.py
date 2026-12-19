"""Unit tests for Voxora Studio portable mode and portable ZIP packager."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import paths, updater
from scripts import make_portable_zip


class PortableModePathsTests(unittest.TestCase):
    def test_portable_flag_enables_portable_mode_and_isolates_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / "PortableApp"
            internal_dir = exe_dir / "_internal"
            internal_dir.mkdir(parents=True)
            fake_exe = exe_dir / "VoxoraStudio.exe"
            fake_exe.write_bytes(b"exe")
            (exe_dir / paths.PORTABLE_MARKER).write_text("portable=1\n", encoding="utf-8")
            fake_local = Path(tmp) / "ShouldNotBeUsed"

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(internal_dir), create=True), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.dict("os.environ", {"LOCALAPPDATA": str(fake_local), "VOXORA_PORTABLE": "", "VOXORA_MODELS_DIR": ""}, clear=False):
                self.assertTrue(paths.is_portable())
                expected_data = exe_dir.resolve() / "data"
                self.assertEqual(paths.user_data_root(), expected_data)
                self.assertEqual(paths.state_dir(), expected_data / "state")
                self.assertEqual(paths.logs_dir(), expected_data / "logs")
                self.assertEqual(paths.outputs_dir(), expected_data / "outputs")
                self.assertEqual(paths.models_dir(), expected_data / "models")
                self.assertEqual(paths.engines_dir(), expected_data / "engines")
                self.assertEqual(paths.updates_dir(), expected_data / "updates")
                self.assertEqual(paths.migrate_legacy_state(), "")
                self.assertFalse(fake_local.exists())

    def test_env_var_enables_portable_mode_in_source(self):
        with mock.patch.dict("os.environ", {"VOXORA_PORTABLE": "1"}, clear=False):
            self.assertTrue(paths.is_portable())
            self.assertEqual(paths.user_data_root(), paths.executable_dir() / "data")

    def test_standard_frozen_mode_stays_non_portable(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / "ProgramFiles"
            internal_dir = exe_dir / "_internal"
            internal_dir.mkdir(parents=True)
            fake_exe = exe_dir / "VoxoraStudio.exe"
            fake_exe.write_bytes(b"exe")
            fake_local = Path(tmp) / "LocalAppData"

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(internal_dir), create=True), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.dict("os.environ", {"LOCALAPPDATA": str(fake_local), "VOXORA_PORTABLE": ""}, clear=False):
                self.assertFalse(paths.is_portable())
                self.assertEqual(paths.user_data_root(), fake_local / paths.USER_DATA_DIRNAME)


class PortableUpdaterGuardTests(unittest.TestCase):
    def test_spawn_installer_blocked_in_portable_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / "VoxoraStudio-0.9.0.exe"
            installer.write_bytes(b"setup")
            with mock.patch.object(updater, "is_portable_install", return_value=True):
                with self.assertRaises(updater.UpdateError):
                    updater.spawn_installer(installer)

    def test_apply_delta_blocked_in_portable_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "VoxoraStudio-0.9.0-delta-0.8.0.vxd"
            archive.write_bytes(b"delta")
            with mock.patch.object(updater, "is_portable_install", return_value=True):
                with self.assertRaises(updater.UpdateError):
                    updater.apply_delta(archive, "0.8.0")


class PortableZipPackagerTests(unittest.TestCase):
    def _make_fake_dist(self, root: Path) -> Path:
        dist = root / "VoxoraStudio-0.8.0"
        (dist / "_internal" / "models" / "ema-onnx").mkdir(parents=True)
        (dist / "_internal" / "state").mkdir(parents=True)
        (dist / "_internal" / "logs").mkdir(parents=True)
        (dist / "_internal" / "outputs").mkdir(parents=True)
        (dist / "data").mkdir(parents=True)
        (dist / "VoxoraStudio.exe").write_bytes(b"M" * (make_portable_zip.MIN_EXE_BYTES + 16))
        (dist / "_internal" / "base_library.zip").write_bytes(b"zip")
        (dist / "_internal" / "models" / "ema-onnx" / "meta.json").write_text("{}", encoding="utf-8")
        # Stray dev/user files that must NOT enter the portable archive.
        (dist / "_internal" / "state" / "settings.json").write_text("{}", encoding="utf-8")
        (dist / "_internal" / "logs" / "app.log").write_text("secret", encoding="utf-8")
        (dist / "_internal" / "outputs" / "voice.wav").write_bytes(b"wav")
        (dist / "data" / "private.json").write_text("{}", encoding="utf-8")
        (dist / ".env").write_text("KEY=SECRET", encoding="utf-8")
        return dist

    def test_build_portable_zip_is_clean_and_writes_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_fake_dist(root)
            out_zip = root / "release" / "VoxoraStudio-0.8.0-portable.zip"
            zip_path, sha_path, digest = make_portable_zip.build_portable_zip("0.8.0", dist, out_zip)

            self.assertTrue(zip_path.is_file())
            self.assertTrue(sha_path.is_file())
            actual = hashlib.sha256(zip_path.read_bytes()).hexdigest()
            self.assertEqual(digest, actual)
            self.assertEqual(
                sha_path.read_text(encoding="utf-8").strip(),
                f"{actual}  VoxoraStudio-0.8.0-portable.zip",
            )

            prefix = "VoxoraStudio-0.8.0-portable/"
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn(f"{prefix}portable.flag", names)
                self.assertIn(f"{prefix}PORTABLE-README.txt", names)
                self.assertIn(f"{prefix}VoxoraStudio.exe", names)
                self.assertIn(f"{prefix}_internal/base_library.zip", names)
                self.assertIn(f"{prefix}_internal/models/ema-onnx/meta.json", names)
                # Ensure no user/dev data leaked in.
                for name in names:
                    self.assertNotIn("/state/", name)
                    self.assertNotIn("/logs/", name)
                    self.assertNotIn("/outputs/", name)
                    self.assertNotIn("/data/", name)
                    self.assertFalse(name.endswith(".env"))


if __name__ == "__main__":
    unittest.main()
