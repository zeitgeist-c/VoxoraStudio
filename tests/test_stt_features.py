"""Tests for STT model downloads, MicRecorder, and unified TTS/STT archive."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from app import main_window, model_manager  # noqa: E402
from app.audio_recorder import MicRecorder  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from stt_engine import TranscriptResult, TranscriptSegment  # noqa: E402

_APP = None


class SttModelManagerTests(unittest.TestCase):
    def test_state_install_and_remove_stt_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("app.paths.user_data_root", return_value=root),
                patch("app.paths.package_root", return_value=root),
                patch("app.hardware.detect", return_value=SimpleNamespace(cuda=False, disk_free_gb=500.0)),
            ):
                before = model_manager.stt_state_for("balbal_v2")
                self.assertFalse(before.installed)
                self.assertTrue(before.download_available)

                def fake_download(repo_id, target_dir, allow_patterns=None, **_kwargs):
                    Path(target_dir).mkdir(parents=True, exist_ok=True)
                    (Path(target_dir) / "model.onnx").write_bytes(b"fake-onnx")
                    return Path(target_dir)

                with patch("app.downloader.download_hf_model", side_effect=fake_download) as dl:
                    after = model_manager.install_stt_engine("balbal_v2")
                dl.assert_called_once()
                self.assertTrue(after.installed)
                self.assertTrue((model_manager.stt_weights_dir("balbal_v2") / "model.onnx").is_file())

                model_manager.remove_stt_engine("balbal_v2")
                self.assertFalse(model_manager.stt_state_for("balbal_v2").installed)

    def test_cohere_state_is_ungated_and_cpu_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("app.paths.user_data_root", return_value=root),
                patch("app.paths.package_root", return_value=root),
            ):
                st = model_manager.stt_state_for("cohere_transcribe")
                self.assertFalse(st.installed)
                self.assertNotIn("HF_TOKEN", st.detail)
                self.assertNotIn("kurulu değil", st.detail)
                self.assertIn("ONNX", st.detail)


class MicRecorderTests(unittest.TestCase):
    def test_records_and_writes_16khz_mono_wav(self):
        class FakeStream:
            def __init__(self, samplerate, channels, dtype, callback):
                self.callback = callback
                self.started = False
                self.stopped = False
                self.closed = False

            def start(self):
                self.started = True
                sample = np.zeros((1600, 1), dtype=np.float32)
                sample[100, 0] = 0.25
                self.callback(sample, 1600, None, None)

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        fake_sd = SimpleNamespace(InputStream=FakeStream)
        with tempfile.TemporaryDirectory() as tmp, patch.dict("sys.modules", {"sounddevice": fake_sd}):
            rec = MicRecorder()
            rec.start()
            self.assertTrue(rec.is_recording)
            wav_path = rec.stop(tmp)
            self.assertFalse(rec.is_recording)
            self.assertTrue(wav_path.is_file())
            self.assertEqual(wav_path.suffix, ".wav")
            import soundfile as sf

            data, sr = sf.read(str(wav_path))
            self.assertEqual(sr, 16_000)
            self.assertEqual(len(data), 1600)


class UnifiedArchiveUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _APP
        _APP = QApplication.instance() or QApplication(["voxora-stt-features-tests"])
        _APP.setQuitOnLastWindowClosed(False)
        cls.app = _APP

    def _window(self, history: list[dict] | None = None):
        saved_hist: list[list[dict]] = []
        hw = SimpleNamespace(
            cuda=False,
            gpu_name="",
            vram_gb=0.0,
            disk_free_gb=500.0,
            ram_gb=16.0,
            cpu_threads=8,
            other_gpu=False,
            other_gpu_name="",
            cuda_comfortable=False,
        )
        patches = (
            patch.object(main_window, "load_settings", return_value={"ui_language": "tr"}),
            patch.object(main_window, "load_history", return_value=list(history or [])),
            patch.object(main_window, "save_settings"),
            patch.object(main_window, "save_history", side_effect=lambda h: saved_hist.append(list(h))),
            patch.object(main_window.audio_player, "stop"),
            patch.object(MainWindow, "_init_engine_async", autospec=True),
            patch.object(MainWindow, "_maybe_show_first_run", autospec=True),
            patch.object(MainWindow, "_update_startup_check", autospec=True),
            patch.object(MainWindow, "_run_update_cleanup", autospec=True),
            patch("app.hardware.detect", return_value=hw),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        win = MainWindow()
        self.addCleanup(win.deleteLater)
        return win, saved_hist

    def test_stt_done_persists_archive_filter_and_restore(self):
        win, saved_hist = self._window(
            history=[{"name": "tts_kayit.mp3", "path": "x.mp3", "text": "Ses metni", "duration": "3 sn"}]
        )
        win._stt_audio_path = "toplanti.mp3"
        result = TranscriptResult(
            text="Toplantı özeti metni",
            segments=[TranscriptSegment(0.0, 2.0, "Toplantı özeti metni")],
            language="tr",
            engine_key="whisper_turbo",
            duration_sec=2.0,
        )
        win._on_stt_done(result)
        self.assertTrue(saved_hist)
        self.assertEqual(win.history[-1]["kind"], "stt")

        # Filter ALL -> 2, tts -> 1, stt -> 1
        win._set_history_kind_filter("ALL")
        self.assertEqual(win.history_list.count(), 2)
        win._set_history_kind_filter("tts")
        self.assertEqual(win.history_list.count(), 1)
        win._set_history_kind_filter("stt")
        self.assertEqual(win.history_list.count(), 1)
        self.assertIn("[STT]", win.history_list.item(0).text())

        # Select STT item & restore text to STT editor
        win.history_list.setCurrentRow(0)
        self.assertFalse(win.btn_regenerate_history.isEnabled())
        win.stt_output_edit.clear()
        win.on_restore_history_text()
        self.assertEqual(win.stt_output_edit.toPlainText(), "Toplantı özeti metni")
        self.assertEqual(win._prod_stack.currentIndex(), 1)
        i18n.set_language("en")


if __name__ == "__main__":
    unittest.main()
