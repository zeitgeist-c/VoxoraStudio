"""Tests for STT registry, subtitle formatters, and Layout B UI."""
from __future__ import annotations

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from app import engines, main_window, stt_engines  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from stt_engine import (  # noqa: E402
    TranscriptResult,
    TranscriptSegment,
    format_json,
    format_srt,
    format_txt,
    format_vtt,
)

_APP = None


class SttRegistryTests(unittest.TestCase):
    def test_all_seven_models_registered(self):
        self.assertEqual(
            stt_engines.keys(),
            (
                "balbal_v2",
                "balbal_v2_manas",
                "whisper_turbo",
                "parakeet_v2",
                "parakeet_v3",
                "qwen3_asr",
                "cohere_transcribe",
            ),
        )

    def test_timestamp_and_hardware_capabilities(self):
        self.assertFalse(stt_engines.spec("balbal_v2").timestamps)
        self.assertFalse(stt_engines.spec("balbal_v2_manas").timestamps)
        for key in ("whisper_turbo", "parakeet_v2", "parakeet_v3", "qwen3_asr", "cohere_transcribe"):
            self.assertTrue(stt_engines.spec(key).timestamps, key)

        qwen = stt_engines.spec("qwen3_asr")
        self.assertFalse(qwen.requires_cuda)
        self.assertTrue(qwen.cpu_ok)
        ok, _ = stt_engines.availability(qwen, cuda=False, disk_free_gb=500.0)
        self.assertTrue(ok)

        cohere = stt_engines.spec("cohere_transcribe")
        self.assertFalse(cohere.gated)
        self.assertTrue(cohere.cpu_ok)

    def test_language_filters(self):
        self.assertTrue(stt_engines.matches_language_filter(stt_engines.spec("balbal_v2"), "tr"))
        self.assertFalse(stt_engines.matches_language_filter(stt_engines.spec("balbal_v2"), "en"))
        self.assertTrue(stt_engines.matches_language_filter(stt_engines.spec("parakeet_v2"), "en"))
        self.assertFalse(stt_engines.matches_language_filter(stt_engines.spec("parakeet_v2"), "tr"))
        self.assertTrue(stt_engines.matches_language_filter(stt_engines.spec("whisper_turbo"), "tr"))
        self.assertTrue(stt_engines.matches_language_filter(stt_engines.spec("whisper_turbo"), "en"))
        self.assertTrue(engines.matches_language_filter(engines.spec("ema"), "tr"))
        self.assertFalse(engines.matches_language_filter(engines.spec("ema"), "en"))


class SttFormatterTests(unittest.TestCase):
    def setUp(self):
        self.result = TranscriptResult(
            text="Merhaba dünya. İkinci cümle.",
            segments=[
                TranscriptSegment(0.0, 2.345, "Merhaba dünya."),
                TranscriptSegment(2.5, 5.1, "İkinci cümle."),
            ],
            language="tr",
            engine_key="whisper_turbo",
            duration_sec=5.1,
        )

    def test_format_txt_plain_and_timestamped(self):
        self.assertEqual(format_txt(self.result), "Merhaba dünya. İkinci cümle.")
        stamped = format_txt(self.result, include_timestamps=True)
        self.assertIn("[00:00.0 → 00:02.3]", stamped)
        self.assertIn("İkinci cümle.", stamped)

    def test_format_srt(self):
        srt = format_srt(self.result)
        self.assertIn("1\n00:00:00,000 --> 00:00:02,345\nMerhaba dünya.", srt)
        self.assertIn("2\n00:00:02,500 --> 00:00:05,100\nİkinci cümle.", srt)

    def test_format_vtt(self):
        vtt = format_vtt(self.result)
        self.assertTrue(vtt.startswith("WEBVTT\n\n"))
        self.assertIn("00:00:00.000 --> 00:00:02.345\nMerhaba dünya.", vtt)

    def test_format_json(self):
        payload = json.loads(format_json(self.result))
        self.assertEqual(payload["engine"], "whisper_turbo")
        self.assertEqual(payload["language"], "tr")
        self.assertEqual(len(payload["segments"]), 2)
        self.assertEqual(payload["segments"][0]["text"], "Merhaba dünya.")

    def test_srt_and_vtt_require_segments(self):
        plain = TranscriptResult(text="Yalnız düz metin", segments=[], engine_key="balbal_v2")
        with self.assertRaises(ValueError):
            format_srt(plain)
        with self.assertRaises(ValueError):
            format_vtt(plain)


class SttLayoutBUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _APP
        _APP = QApplication.instance() or QApplication(["voxora-stt-tests"])
        _APP.setQuitOnLastWindowClosed(False)
        cls.app = _APP

    def _window(self, settings: dict | None = None, *, cuda: bool = False):
        saved: list[dict] = []
        hw = SimpleNamespace(
            cuda=cuda,
            gpu_name="RTX 4070" if cuda else "",
            vram_gb=12.0 if cuda else 0.0,
            disk_free_gb=500.0,
            ram_gb=32.0,
            cpu_threads=16,
            other_gpu=False,
            other_gpu_name="",
            cuda_comfortable=cuda,
        )
        patches = (
            patch.object(main_window, "load_settings", return_value=dict(settings or {})),
            patch.object(main_window, "load_history", return_value=[]),
            patch.object(main_window, "save_settings", side_effect=lambda d: saved.append(dict(d))),
            patch.object(main_window, "save_history"),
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
        return win, saved

    def test_top_nav_stays_five_and_mode_switches(self):
        win, _ = self._window({"ui_language": "tr"})
        self.assertEqual(win.pages.count(), 5)
        self.assertEqual(win._prod_stack.currentIndex(), 0)
        win._switch_production_mode(1)
        self.assertEqual(win._prod_stack.currentIndex(), 1)
        self.assertEqual(win._prod_action_stack.currentIndex(), 1)
        win._switch_production_mode(0)
        self.assertEqual(win._prod_stack.currentIndex(), 0)
        i18n.set_language("en")

    def test_timestamp_checkbox_auto_locks_for_balbal(self):
        win, saved = self._window({"ui_language": "tr"})
        win.stt_engine_combo.setCurrentIndex(win.stt_engine_combo.findData("balbal_v2_manas"))
        self.assertFalse(win.stt_timestamps_cb.isEnabled())
        self.assertFalse(win.stt_timestamps_cb.isChecked())
        self.assertIn("üretmez", win.stt_timestamps_note.text())

        win.stt_engine_combo.setCurrentIndex(win.stt_engine_combo.findData("whisper_turbo"))
        self.assertTrue(win.stt_timestamps_cb.isEnabled())
        self.assertEqual(saved[-1]["stt_engine"], "whisper_turbo")
        self.assertIn("stt_timestamps", saved[-1])
        self.assertIn("stt_output_format", saved[-1])
        i18n.set_language("en")

    def test_models_page_has_tts_and_stt_grids_and_filters(self):
        win, _ = self._window({"ui_language": "tr"})
        self.assertEqual(len(win._model_cards), 4)
        self.assertEqual(len(win._stt_model_cards), 7)
        win._switch_models_category("STT")
        self.assertTrue(win._btn_models_stt.isChecked())
        win._set_models_lang_filter("tr")
        self.assertFalse(win._stt_model_cards["balbal_v2"]["card"].isHidden())
        self.assertTrue(win._stt_model_cards["parakeet_v2"]["card"].isHidden())
        win._set_models_lang_filter("en")
        self.assertFalse(win._stt_model_cards["parakeet_v2"]["card"].isHidden())
        self.assertTrue(win._stt_model_cards["balbal_v2"]["card"].isHidden())

        # Inline cancel button present on STT & TTS cards
        self.assertIn("cancel", win._stt_model_cards["parakeet_v2"])
        self.assertIn("cancel", win._model_cards["chatterbox"])
        self.assertTrue(win._stt_model_cards["parakeet_v2"]["cancel"].isHidden())

        # Live badge retranslation: Turkish vs English
        i18n.set_language("tr")
        win._refresh_models_page()
        tr_texts = [lbl.text() for lbl, _, _ in win._stt_model_cards["parakeet_v2"]["badge_bindings"]]
        self.assertIn("İngilizce", tr_texts)
        self.assertIn("⏱ Var", tr_texts)

        i18n.set_language("en")
        win._refresh_models_page()
        en_texts = [lbl.text() for lbl, _, _ in win._stt_model_cards["parakeet_v2"]["badge_bindings"]]
        self.assertIn("English", en_texts)
        self.assertIn("⏱ Available", en_texts)

    def test_srt_and_vtt_buttons_follow_timestamp_availability(self):
        win, _ = self._window({"ui_language": "tr"})
        plain = TranscriptResult(text="Deneme metni", segments=[], engine_key="balbal_v2")
        win._on_stt_done(plain)
        self.assertFalse(win.btn_stt_save_srt.isEnabled())
        self.assertFalse(win.btn_stt_save_vtt.isEnabled())

        timed = TranscriptResult(
            text="Deneme metni",
            segments=[TranscriptSegment(0.0, 1.5, "Deneme metni")],
            engine_key="whisper_turbo",
        )
        win._on_stt_done(timed)
        self.assertTrue(win.btn_stt_save_srt.isEnabled())
        self.assertTrue(win.btn_stt_save_vtt.isEnabled())
        i18n.set_language("en")

    def test_stt_production_screen_has_live_timestamp_checkbox_synced_with_settings(self):
        win, _ = self._window({"ui_language": "tr"})
        # whisper_turbo supports timestamps
        win._stt_engine_name = "whisper_turbo"
        win._apply_stt_engine_ui_state("whisper_turbo")
        self.assertTrue(win.stt_live_timestamps_cb.isEnabled())
        win.stt_live_timestamps_cb.setChecked(False)
        self.assertFalse(win._stt_timestamps_pref)
        self.assertFalse(win.stt_timestamps_cb.isChecked())
        win.stt_live_timestamps_cb.setChecked(True)
        self.assertTrue(win._stt_timestamps_pref)
        self.assertTrue(win.stt_timestamps_cb.isChecked())

        # balbal_v2 does not support timestamps -> locked off
        win._stt_engine_name = "balbal_v2"
        win._apply_stt_engine_ui_state("balbal_v2")
        self.assertFalse(win.stt_live_timestamps_cb.isEnabled())
        self.assertFalse(win.stt_live_timestamps_cb.isChecked())
        i18n.set_language("en")

    def test_transcribe_opens_progress_dialog_and_updates_eta(self):
        import tempfile
        from pathlib import Path

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            audio_file = Path(tf.name)
            tf.write(b"RIFF")
        try:
            win, _ = self._window({"ui_language": "tr"})
            win._stt_audio_path = str(audio_file)
            with patch("app.main_window.TranscribeWorker") as worker_cls:
                fake_worker = worker_cls.return_value
                fake_worker.isRunning.return_value = False
                ok = win.on_transcribe()
            self.assertTrue(ok)
            self.assertIsNotNone(win._stt_dialog)
            win._stt_dialog._seconds = 10
            win._on_stt_progress(50, "Yazıya çevriliyor", "Parça 1/2")
            self.assertIn("%50", win._stt_dialog.status_label.text())
            self.assertIn("Kalan", win._stt_dialog.status_label.text())
            self.assertEqual(win.progress.value(), 500)
            win._stt_dialog.close()
        finally:
            audio_file.unlink(missing_ok=True)
        i18n.set_language("en")

    def test_gpu_first_provider_selection(self):
        from app import hardware

        with patch.object(hardware, "detect", return_value=hardware.HardwareProfile(cuda=True, gpu_name="RTX 4070")), \
             patch("onnxruntime.get_available_providers", return_value=["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]):
            self.assertEqual(
                hardware.preferred_onnx_providers(allow_directml=True),
                ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"],
            )
            self.assertEqual(
                hardware.preferred_onnx_providers(allow_directml=False),
                ["CUDAExecutionProvider", "CPUExecutionProvider"],
            )
            self.assertEqual(
                hardware.preferred_sherpa_providers(),
                ["cuda", "directml", "cpu"],
            )

        with patch.object(hardware, "detect", return_value=hardware.HardwareProfile(cuda=False, other_gpu=True, other_gpu_name="AMD Radeon")):
            self.assertEqual(
                hardware.preferred_sherpa_providers(),
                ["directml", "cpu"],
            )


if __name__ == "__main__":
    unittest.main()
