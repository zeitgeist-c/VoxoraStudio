"""Model yöneticisi testleri — durum makinesi, pin okuma, kurulum akışı.

Gerçek ağa çıkılmaz; indirici ve paket kurucu taklit edilir. Amaç: yanlış
"kurulu" demek (kullanıcı motoru seçer, yüklenmez) ve yarım kurulumu gizlemek
gibi hataları yakalamak.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import downloader, engine_pack, engines, hardware, model_manager
from i18n import set_language as _set_test_language


class ModelManagerTests(unittest.TestCase):
    def setUp(self):
        _set_test_language("tr")
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._patches = [
            patch("app.paths.user_data_root", return_value=self.root),
            patch("app.paths.package_root", return_value=self.root),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        _set_test_language("en")
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    # --- pin dosyası ------------------------------------------------------
    def test_pins_file_is_readable(self):
        data = model_manager.pins()
        self.assertIn("engines", data)
        self.assertIn("chatterbox", data["engines"])
        self.assertIn("voxcpm2", data["engines"])

    def test_every_downloadable_engine_has_a_pin(self):
        for spec in engines.ordered():
            if spec.bundled:
                continue
            entry = (model_manager.pins().get("engines") or {}).get(spec.key)
            self.assertIsNotNone(entry, f"{spec.key} için pin yok")
            self.assertIn("runtime", entry)
            self.assertIn("weights", entry)
            self.assertTrue(entry["weights"]["repo_id"])

    def test_missing_pins_file_returns_empty(self):
        with patch.object(model_manager, "_manifest_path", return_value=self.root / "yok.json"):
            self.assertEqual(model_manager.pins(), {})

    # --- URL üretimi ------------------------------------------------------
    def test_urls_are_built_from_pins(self):
        runtime_url, weights_repo = model_manager.urls_for("chatterbox")
        self.assertIn("github.com", runtime_url)
        self.assertIn("engines-v1", runtime_url)
        self.assertIn(".vxp", runtime_url)
        self.assertEqual(weights_repo, "ResembleAI/chatterbox")

    def test_urls_empty_when_pack_not_published(self):
        fake_pins = {"release_repo": "x/y", "tag": "t", "engines": {
            "chatterbox": {"runtime": {"file": ""}, "weights": {"repo_id": ""}}
        }}
        with patch.object(model_manager, "pins", return_value=fake_pins):
            self.assertEqual(model_manager.urls_for("chatterbox"), ("", ""))

    # --- durum ------------------------------------------------------------
    def test_ema_is_always_installed(self):
        state = model_manager.state_for("ema")
        self.assertTrue(state.bundled)
        self.assertTrue(state.installed)
        self.assertIn("programla gelir", state.status_text())

    def test_fresh_machine_reports_not_installed(self):
        state = model_manager.state_for("chatterbox")
        self.assertFalse(state.installed)
        self.assertFalse(state.partial)
        self.assertEqual(state.status_text(), "İndirilmedi")

    def test_unpublished_pack_is_marked(self):
        fake_pins = {"release_repo": "x/y", "tag": "t", "engines": {
            "chatterbox": {"runtime": {"file": ""}, "weights": {"repo_id": ""}}
        }}
        with patch.object(model_manager, "pins", return_value=fake_pins):
            state = model_manager.state_for("chatterbox")
        self.assertFalse(state.download_available)
        self.assertEqual(state.status_text(), "Henüz yayınlanmadı")
        self.assertIn("yayınlanmadı", state.detail)

    def test_partial_install_is_visible(self):
        """Yalnız kütüphane kuruluysa durum "yarım" demeli, "kurulu" değil."""
        (self.root / "engines" / "chatterbox" / "site-packages").mkdir(parents=True)
        (self.root / "engines" / "chatterbox" / "installed.json").write_text(
            json.dumps({"engine": "chatterbox", "engine_version": "1.0.1"}))
        state = model_manager.state_for("chatterbox")
        self.assertTrue(state.runtime_ok)
        self.assertFalse(state.weights_ok)
        self.assertFalse(state.installed)
        self.assertTrue(state.partial)
        self.assertIn("ağırlıklar", state.status_text())

    def test_weights_only_is_partial(self):
        weights = model_manager.weights_dir("chatterbox")
        weights.mkdir(parents=True)
        for name in model_manager.pins()["engines"]["chatterbox"]["weights"]["files"]:
            (weights / name).write_bytes(b"x")
        state = model_manager.state_for("chatterbox")
        self.assertFalse(state.runtime_ok)
        self.assertTrue(state.weights_ok)
        self.assertFalse(state.installed)
        self.assertIn("motor dosyaları", state.status_text())

    def test_pinned_runtime_update_keeps_weights_and_requires_runtime(self):
        target = self.root / "engines" / "chatterbox"
        (target / "site-packages").mkdir(parents=True)
        (target / "installed.json").write_text(json.dumps({"engine_version": "0.0.1"}))
        weights = model_manager.weights_dir("chatterbox")
        weights.mkdir(parents=True)
        for name in model_manager.pins()["engines"]["chatterbox"]["weights"]["files"]:
            (weights / name).write_bytes(b"w")
        data = model_manager.pins()
        data["engines"]["chatterbox"]["runtime"]["version"] = "1.0.1"
        with patch.object(model_manager, "pins", return_value=data):
            state = model_manager.state_for("chatterbox")
        self.assertFalse(state.runtime_ok)
        self.assertTrue(state.weights_ok)
        self.assertTrue(state.partial)

    def test_fully_installed(self):
        engine_pack_dir = self.root / "engines" / "chatterbox" / "site-packages"
        engine_pack_dir.mkdir(parents=True)
        (self.root / "engines" / "chatterbox" / "installed.json").write_text(
            json.dumps({"engine": "chatterbox", "engine_version": "1.0.1"}))
        weights = model_manager.weights_dir("chatterbox")
        weights.mkdir(parents=True)
        for name in model_manager.pins()["engines"]["chatterbox"]["weights"]["files"]:
            (weights / name).write_bytes(b"x")
        state = model_manager.state_for("chatterbox")
        self.assertTrue(state.installed)
        self.assertFalse(state.partial)
        self.assertEqual(state.status_text(), "Kurulu")

    def test_weights_dir_for_ema_prefers_bundled(self):
        bundled = self.root / "models" / "ema-onnx"
        bundled.mkdir(parents=True)
        self.assertEqual(model_manager.weights_dir("ema"), bundled)

    def test_weights_dir_for_downloadable_engine_uses_user_data(self):
        self.assertEqual(
            model_manager.weights_dir("chatterbox"),
            self.root / "models" / "chatterbox",
        )

    # --- kurulum akışı ----------------------------------------------------
    def test_cuda_gate_rejects_direct_install_before_network(self):
        with patch("app.hardware.detect", return_value=hardware.HardwareProfile()), \
             patch.object(model_manager, "urls_for") as urls, \
             patch.object(downloader, "download_file") as download:
            with self.assertRaisesRegex(downloader.DownloadError, "CUDA"):
                model_manager.install_engine("voxcpm2")
        urls.assert_not_called()
        download.assert_not_called()

    def test_install_calls_runtime_then_weights(self):
        calls: list[str] = []

        def fake_download_file(url, dest, **kwargs):
            calls.append("runtime")
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"pack")
            return Path(dest)

        def fake_install_pack(path, **_kwargs):
            calls.append("install")
            target = self.root / "engines" / "chatterbox"
            (target / "site-packages").mkdir(parents=True, exist_ok=True)
            (target / "installed.json").write_text(json.dumps({"engine_version": "1.0.1"}))
            return engine_pack.Manifest(
                engine="chatterbox", engine_version="1.0.1", python="3.11",
                platform="win_amd64", files=())

        def fake_hf(repo, dest, **_kwargs):
            calls.append("weights")
            target = Path(dest)
            target.mkdir(parents=True, exist_ok=True)
            for name in model_manager.pins()["engines"]["chatterbox"]["weights"]["files"]:
                (target / name).write_bytes(b"w")
            return target

        with patch.object(downloader, "download_file", side_effect=fake_download_file), \
             patch.object(engine_pack, "install_pack", side_effect=fake_install_pack), \
             patch.object(downloader, "download_hf_model", side_effect=fake_hf):
            state = model_manager.install_engine("chatterbox")

        self.assertEqual(calls, ["runtime", "install", "weights"])
        self.assertTrue(state.installed)

    def test_install_skips_runtime_when_present(self):
        """Kütüphane kuruluysa yalnız ağırlık iner (3 GB'lık paket yeniden inmez)."""
        target = self.root / "engines" / "chatterbox"
        (target / "site-packages").mkdir(parents=True)
        (target / "installed.json").write_text(json.dumps({"engine_version": "1.0.1"}))
        calls: list[str] = []

        def fake_hf(repo, dest, **_kwargs):
            calls.append("weights")
            t = Path(dest)
            t.mkdir(parents=True, exist_ok=True)
            for name in model_manager.pins()["engines"]["chatterbox"]["weights"]["files"]:
                (t / name).write_bytes(b"w")
            return t

        with patch.object(downloader, "download_file") as dl, \
             patch.object(downloader, "download_hf_model", side_effect=fake_hf):
            model_manager.install_engine("chatterbox")
        dl.assert_not_called()
        self.assertEqual(calls, ["weights"])

    def test_install_refuses_unpublished_engine(self):
        fake_pins = {"release_repo": "", "tag": "", "engines": {}}
        with patch.object(model_manager, "pins", return_value=fake_pins):
            with self.assertRaises(downloader.DownloadError) as ctx:
                model_manager.install_engine("chatterbox")
        self.assertIn("yayınlanmadı", str(ctx.exception))

    def test_install_of_bundled_engine_is_noop(self):
        state = model_manager.install_engine("ema")
        self.assertTrue(state.installed)

    def test_remove_refuses_bundled_engine(self):
        with self.assertRaises(downloader.DownloadError):
            model_manager.remove_engine("ema")

    def test_remove_clears_runtime_and_weights(self):
        target = self.root / "engines" / "chatterbox"
        (target / "site-packages").mkdir(parents=True)
        (target / "installed.json").write_text(json.dumps({"engine_version": "1.0.1"}))
        weights = model_manager.weights_dir("chatterbox")
        weights.mkdir(parents=True)
        (weights / "x.bin").write_bytes(b"x")
        model_manager.remove_engine("chatterbox")
        self.assertFalse(target.exists())
        self.assertFalse(weights.exists())

    def test_remove_keeps_weights_when_asked(self):
        target = self.root / "engines" / "chatterbox"
        (target / "site-packages").mkdir(parents=True)
        (target / "installed.json").write_text(json.dumps({"engine_version": "1.0.1"}))
        weights = model_manager.weights_dir("chatterbox")
        weights.mkdir(parents=True)
        (weights / "x.bin").write_bytes(b"x")
        model_manager.remove_engine("chatterbox", remove_weights=False)
        self.assertFalse(target.exists())
        self.assertTrue(weights.exists())


class VoxCpmAdapterTests(unittest.TestCase):
    def test_adapter_reports_48k_and_languages(self):
        from app import voxcpm_engine

        adapter = voxcpm_engine.VoxCpmAdapter.__new__(voxcpm_engine.VoxCpmAdapter)
        adapter.sample_rate = voxcpm_engine.SAMPLE_RATE
        adapter.device_name = "cuda"
        self.assertEqual(adapter.sample_rate, 48_000)
        self.assertFalse(adapter.accepts_speed)
        self.assertFalse(adapter.single_language)

    def test_weight_files_are_complete(self):
        from app import voxcpm_engine

        self.assertIn("model.safetensors", voxcpm_engine.WEIGHT_FILES)
        self.assertIn("audiovae.pth", voxcpm_engine.WEIGHT_FILES)
        self.assertIn("tokenizer.json", voxcpm_engine.WEIGHT_FILES)
        # Pin dosyası ile kod aynı listeyi bilmeli.
        pinned = model_manager.pins()["engines"]["voxcpm2"]["weights"]["files"]
        self.assertEqual(set(pinned), set(voxcpm_engine.WEIGHT_FILES))

    def test_voxcpm2_and_trendyol_are_download_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root):
                _set_test_language("tr")
                for key in ("voxcpm2", "trendyol_tts"):
                    state = model_manager.state_for(key)
                    self.assertTrue(state.download_available, f"{key} indirilebilir olmalı")
                    self.assertEqual(state.status_text(), "İndirilmedi")
                    self.assertNotIn("yayınlanmadı", state.detail)
                _set_test_language("en")

    def test_voxcpm2_install_and_remove_flow_with_pip_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls: list[str] = []

            def fake_pip(rt_key, packages, *, version, **_kwargs):
                calls.append(f"pip:{rt_key}:{','.join(packages)}")
                target = root / "engines" / rt_key
                (target / "site-packages").mkdir(parents=True, exist_ok=True)
                (target / "installed.json").write_text(
                    json.dumps({"engine": rt_key, "engine_version": version}),
                    encoding="utf-8",
                )

            def fake_hf(repo, dest, **_kwargs):
                calls.append(f"hf:{repo}")
                t = Path(dest)
                t.mkdir(parents=True, exist_ok=True)
                for name in model_manager.pins()["engines"]["voxcpm2"]["weights"]["files"]:
                    (t / name).write_bytes(b"w")
                return t

            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch("app.hardware.detect", return_value=hardware.HardwareProfile(cuda=True, gpu_name="RTX 4090", vram_gb=24.0)), \
                 patch.object(model_manager, "_install_pip_runtime", side_effect=fake_pip), \
                 patch.object(downloader, "download_hf_model", side_effect=fake_hf):
                state = model_manager.install_engine("voxcpm2")
                self.assertTrue(state.installed)
                self.assertEqual(calls, ["pip:voxcpm2:voxcpm>=2.0", "hf:openbmb/VoxCPM2"])

                # Remove clears both weights and runtime
                model_manager.remove_engine("voxcpm2")
                self.assertFalse(model_manager.weights_dir("voxcpm2").exists())
                self.assertFalse((root / "engines" / "voxcpm2").exists())

    def test_trendyol_shares_runtime_and_preserves_when_voxcpm2_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Install shared runtime + both model weights
            rt_dir = root / "engines" / "voxcpm2"
            (rt_dir / "site-packages").mkdir(parents=True)
            (rt_dir / "installed.json").write_text(json.dumps({"engine_version": "2.0.0"}))
            for key in ("voxcpm2", "trendyol_tts"):
                w = root / "models" / key
                w.mkdir(parents=True)
                for name in model_manager.pins()["engines"][key]["weights"]["files"]:
                    (w / name).write_bytes(b"w")

            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root):
                self.assertTrue(model_manager.state_for("trendyol_tts").installed)
                # Removing trendyol_tts must keep shared runtime while voxcpm2 weights exist
                model_manager.remove_engine("trendyol_tts")
                self.assertFalse((root / "models" / "trendyol_tts").exists())
                self.assertTrue(rt_dir.exists())
                # Removing voxcpm2 afterwards cleans the shared runtime too
                model_manager.remove_engine("voxcpm2")
                self.assertFalse((root / "models" / "voxcpm2").exists())
                self.assertFalse(rt_dir.exists())

    def test_synthesize_tr_en_voice_design_and_cloning(self):
        import types
        import numpy as np
        from app import voxcpm_engine

        calls: list[dict] = []

        class FakeTtsModel:
            sample_rate = 48_000

        class FakeVoxCPM:
            tts_model = FakeTtsModel()

            @classmethod
            def from_pretrained(cls, path, **kwargs):
                calls.append({"load_path": path, "load_kwargs": kwargs})
                return cls()

            def generate(self, text, **kwargs):
                calls.append({"text": text, "gen_kwargs": kwargs})
                return np.zeros(4800, dtype=np.float32)

        fake_mod = types.SimpleNamespace(VoxCPM=FakeVoxCPM)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            w_dir = root / "models" / "voxcpm2"
            w_dir.mkdir(parents=True)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch.dict("sys.modules", {"voxcpm": fake_mod}):
                adapter = voxcpm_engine.VoxCpmAdapter(device="cuda")
                out_tr = adapter.synthesize("(sakin kadın sesi) Merhaba dünya, nasılsınız?")
                out_en = adapter.synthesize(
                    "Hello world, voice cloning test.",
                    audio_prompt_path="speaker.wav",
                    cfg_weight=0.5,  # must be ignored in favor of calibrated cfg_value 2.0
                )
        self.assertEqual(adapter.sample_rate, 48_000)
        self.assertEqual(out_tr.dtype, np.float32)
        self.assertEqual(out_en.shape, (4800,))
        self.assertEqual(calls[0]["load_kwargs"]["load_denoiser"], False)
        self.assertEqual(calls[1]["text"], "(sakin kadın sesi) Merhaba dünya, nasılsınız?")
        self.assertIsNone(calls[1]["gen_kwargs"]["reference_wav_path"])
        self.assertEqual(calls[2]["gen_kwargs"]["reference_wav_path"], "speaker.wav")
        self.assertEqual(calls[2]["gen_kwargs"]["cfg_value"], 2.0)

    def test_find_pip_python_in_frozen_mode_picks_compatible_python(self):
        import types

        def fake_run(cmd, **_kwargs):
            if "-3.11" in cmd:
                return types.SimpleNamespace(returncode=0, stdout="3.11\n")
            return types.SimpleNamespace(returncode=1, stdout="")

        with patch("app.model_manager.sys.frozen", True, create=True), \
             patch("app.model_manager.shutil.which", side_effect=lambda name: "py.exe" if name == "py" else None), \
             patch("app.model_manager.subprocess.run", side_effect=fake_run):
            found = model_manager._find_pip_python(require_voxcpm_abi=True)
        self.assertIsNotNone(found)
        cmd, ver = found
        self.assertEqual(cmd, ["py", "-3.11"])
        self.assertEqual(ver, (3, 11))

    def test_pip_runtime_uses_cuda_index_on_cuda_machine(self):
        import types

        captured_cmds: list[list[str]] = []

        class FakeProc:
            returncode = 0
            stderr = None
            stdout = None

            def poll(self):
                return 0

        def fake_popen(cmd, **_kwargs):
            captured_cmds.append(list(cmd))
            return FakeProc()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch("app.model_manager._find_pip_python", return_value=(["python"], (3, 11))), \
                 patch("app.hardware.detect", return_value=hardware.HardwareProfile(cuda=True, gpu_name="RTX 4090")), \
                 patch("app.model_manager.subprocess.Popen", side_effect=fake_popen):
                model_manager._install_pip_runtime(
                    "voxcpm2", ["voxcpm>=2.0"], version="2.0.0"
                )
        self.assertEqual(len(captured_cmds), 1)
        self.assertIn("--extra-index-url", captured_cmds[0])
        self.assertIn("https://download.pytorch.org/whl/cu124", captured_cmds[0])

    def test_pip_runtime_drains_large_stdout_and_reports_progress(self):
        import subprocess as real_subprocess
        import sys

        captured_cmds: list[list[str]] = []
        progress_events: list[downloader.DownloadProgress] = []
        real_popen = real_subprocess.Popen

        def fake_popen(cmd, **kwargs):
            captured_cmds.append(list(cmd))
            script = (
                "import time\n"
                "for i in range(2000):\n"
                "    print('Downloading pkg-' + str(i) + ' ' + 'x'*50)\n"
                "print('Successfully installed voxcpm-2.0.0')\n"
            )
            return real_popen([sys.executable, "-c", script], **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch("app.model_manager._find_pip_python", return_value=([sys.executable], (3, 11))), \
                 patch("app.hardware.detect", return_value=hardware.HardwareProfile(cuda=False)), \
                 patch("app.model_manager.subprocess.Popen", side_effect=fake_popen):
                model_manager._install_pip_runtime(
                    "voxcpm2",
                    ["voxcpm>=2.0"],
                    version="2.0.0",
                    on_progress=progress_events.append,
                )
        self.assertEqual(len(captured_cmds), 1)
        self.assertIn("--progress-bar", captured_cmds[0])
        self.assertIn("off", captured_cmds[0])
        self.assertTrue(any("Downloading pkg-" in ev.filename for ev in progress_events))

    def test_pip_runtime_surfaces_tail_error_on_failure(self):
        import subprocess as real_subprocess
        import sys

        real_popen = real_subprocess.Popen

        def fake_popen(_cmd, **kwargs):
            script = (
                "import sys\n"
                "print('Collecting voxcpm>=2.0')\n"
                "print('ERROR: Could not find a version that satisfies the requirement voxcpm>=2.0')\n"
                "sys.exit(1)\n"
            )
            return real_popen([sys.executable, "-c", script], **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch("app.model_manager._find_pip_python", return_value=([sys.executable], (3, 11))), \
                 patch("app.hardware.detect", return_value=hardware.HardwareProfile(cuda=False)), \
                 patch("app.model_manager.subprocess.Popen", side_effect=fake_popen):
                with self.assertRaises(downloader.DownloadError) as ctx:
                    model_manager._install_pip_runtime(
                        "voxcpm2", ["voxcpm>=2.0"], version="2.0.0"
                    )
        self.assertIn("ERROR: Could not find a version", str(ctx.exception))

    def test_voxcpm_load_disables_optimize_without_triton(self):
        import types
        from app import voxcpm_engine

        captured: list[dict] = []

        class FakeTtsModel:
            sample_rate = 48_000

        class FakeVoxCPM:
            tts_model = FakeTtsModel()

            @classmethod
            def from_pretrained(cls, path, **kwargs):
                captured.append(kwargs)
                return cls()

        fake_mod = types.SimpleNamespace(VoxCPM=FakeVoxCPM)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models" / "voxcpm2").mkdir(parents=True)
            with patch("app.paths.user_data_root", return_value=root), \
                 patch("app.paths.package_root", return_value=root), \
                 patch("app.voxcpm_engine.importlib.util.find_spec", return_value=None), \
                 patch.dict("sys.modules", {"voxcpm": fake_mod}):
                adapter = voxcpm_engine.VoxCpmAdapter(device="cuda")
                adapter.load()
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0]["optimize"])


class DownloadPatternTests(unittest.TestCase):
    def test_download_hf_model_supports_glob_and_mixed_patterns(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        manifest = {
            "sha": "abc123",
            "siblings": [
                {"rfilename": "config.json", "size": 10},
                {"rfilename": "onnx/model.onnx", "size": 20},
                {"rfilename": "onnx/model.onnx.data", "size": 30},
                {"rfilename": "lm/model.binary", "size": 40},
                {"rfilename": "README.md", "size": 50},
            ],
        }
        downloaded: list[str] = []

        def fake_download_file(url, dest, **_kwargs):
            downloaded.append(Path(dest).as_posix())
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"ok")
            return Path(dest)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(downloader, "_hf_manifest", return_value=manifest), \
                 patch.object(downloader, "download_file", side_effect=fake_download_file):
                downloader.download_hf_model(
                    "org/repo",
                    tmp,
                    allow_patterns=["config.json", "*.onnx", "*.onnx.data", "lm/*", "*.nemo"],
                )
        self.assertEqual(len(downloaded), 4)
        self.assertTrue(any(p.endswith("config.json") for p in downloaded))
        self.assertTrue(any(p.endswith("onnx/model.onnx") for p in downloaded))
        self.assertTrue(any(p.endswith("onnx/model.onnx.data") for p in downloaded))
        self.assertTrue(any(p.endswith("lm/model.binary") for p in downloaded))
        self.assertFalse(any(p.endswith("README.md") for p in downloaded))

    def test_download_hf_model_raises_when_exact_file_missing(self):
        import tempfile
        from unittest.mock import patch

        manifest = {"sha": "abc123", "siblings": [{"rfilename": "other.json", "size": 5}]}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(downloader, "_hf_manifest", return_value=manifest):
                with self.assertRaises(downloader.DownloadError) as ctx:
                    downloader.download_hf_model("org/repo", tmp, allow_patterns=["config.json"])
        self.assertIn("config.json", str(ctx.exception))

    def test_download_hf_model_raises_when_globs_match_nothing(self):
        import tempfile
        from unittest.mock import patch

        manifest = {"sha": "abc123", "siblings": [{"rfilename": "README.md", "size": 5}]}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(downloader, "_hf_manifest", return_value=manifest):
                with self.assertRaises(downloader.DownloadError):
                    downloader.download_hf_model("org/repo", tmp, allow_patterns=["*.onnx", "*.nemo"])

    def test_hf_manifest_401_403_reports_access_denied(self):
        import urllib.error
        from unittest.mock import patch

        for code in (401, 403):
            err = urllib.error.HTTPError("https://huggingface.co/api/models/org/r", code, "err", {}, None)
            with patch.object(downloader, "_open", side_effect=err):
                with self.assertRaises(downloader.DownloadError) as ctx:
                    downloader._hf_manifest("org/r")
            self.assertIn(str(code), str(ctx.exception))
            self.assertIn("HF_TOKEN", str(ctx.exception))

    def test_worker_progress_handles_over_2gb_without_overflow(self):
        from PyQt6.QtWidgets import QApplication
        from app.workers import SttModelInstallWorker, ModelInstallWorker

        QApplication.instance() or QApplication([])
        received: list[tuple] = []
        big_total = 3_500_000_000  # > 2.14 GB (signed 32-bit int max)
        big_done = 2_472_222_720

        w1 = SttModelInstallWorker("parakeet_v2")
        w1.progress.connect(lambda d, t, s, r: received.append((d, t, s, r)))
        w1.progress.emit(big_done, big_total, 10_000_000.0, 102.0)

        w2 = ModelInstallWorker("chatterbox")
        w2.progress.connect(lambda d, t, s, r: received.append((d, t, s, r)))
        w2.progress.emit(big_done, big_total, 10_000_000.0, 102.0)

        self.assertEqual(len(received), 2)
        self.assertEqual(received[0][0], big_done)
        self.assertEqual(received[0][1], big_total)

    def test_download_hf_model_emits_cumulative_multi_file_progress(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        manifest = {
            "sha": "rev1",
            "siblings": [
                {"rfilename": "a.bin", "size": 100},
                {"rfilename": "b.bin", "size": 200},
            ],
        }
        events: list[tuple[int, int]] = []

        def fake_dl(url, dest, *, expected_size=0, on_progress=None, **_kwargs):
            if on_progress:
                on_progress(downloader.DownloadProgress(expected_size // 2, expected_size, 50.0, 1.0, Path(dest).name))
                on_progress(downloader.DownloadProgress(expected_size, expected_size, 50.0, 0.0, Path(dest).name))
            Path(dest).write_bytes(b"x" * expected_size)
            return Path(dest)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(downloader, "_hf_manifest", return_value=manifest), \
                 patch.object(downloader, "download_file", side_effect=fake_dl):
                downloader.download_hf_model(
                    "org/repo",
                    tmp,
                    allow_patterns=["a.bin", "b.bin"],
                    on_progress=lambda p: events.append((p.completed, p.total)),
                )
        # Final event MUST equal full combined 300/300 bytes!
        self.assertEqual(events[-1], (300, 300))
        self.assertTrue(all(tot == 300 for _, tot in events))


if __name__ == "__main__":
    unittest.main()
