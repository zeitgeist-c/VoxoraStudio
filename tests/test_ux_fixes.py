"""Regression tests for dark theme, engine sync, SaveBanner, and live i18n."""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from app import main_window  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from app.theme import theme_tokens  # noqa: E402

_APP = None


class UxFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _APP
        _APP = QApplication.instance() or QApplication(["voxora-ux-fixes-tests"])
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

    def test_dark_theme_uses_slate_studio_palette(self):
        self.assertEqual(theme_tokens("dark")["colors"]["window"], "#1C1F26")

    def test_ui_language_is_persisted_on_save(self):
        win, saved = self._window({"ui_language": "en"})
        win.ui_lang_combo.setCurrentIndex(win.ui_lang_combo.findData("tr"))
        win._save_current_settings()
        self.assertTrue(saved)
        self.assertEqual(saved[-1]["ui_language"], "tr")
        i18n.set_language("en")

    def test_live_retranslate_updates_generate_button_and_cuda_warning(self):
        win, _ = self._window({"ui_language": "en"}, cuda=False)
        self.assertEqual(win.btn_generate.text(), "Produce Voice")
        vox_card = win._model_cards["voxcpm2"]
        self.assertIn("CUDA", vox_card["warn"].text())
        self.assertIn("No NVIDIA", vox_card["warn"].text())

        win.ui_lang_combo.setCurrentIndex(win.ui_lang_combo.findData("tr"))
        self.assertEqual(win.btn_generate.text(), "Ses Üret")
        self.assertTrue(vox_card["warn"].isVisibleTo(win) or not vox_card["warn"].isHidden())
        self.assertIn("Bu bilgisayarda NVIDIA", vox_card["warn"].text())
        self.assertNotIn("No NVIDIA", vox_card["warn"].text())
        self.assertNotEqual(vox_card["note"].text(), vox_card["warn"].text())
        i18n.set_language("en")

    def test_generate_and_settings_engine_combos_stay_in_sync(self):
        win, _ = self._window({"ui_language": "tr"}, cuda=True)
        win.generate_engine_combo.setCurrentIndex(win.generate_engine_combo.findData("chatterbox"))
        self.assertEqual(win._engine_name, "chatterbox")
        self.assertEqual(win.engine_combo.currentData(), "chatterbox")

        win.engine_combo.setCurrentIndex(win.engine_combo.findData("ema"))
        self.assertEqual(win._engine_name, "ema")
        self.assertEqual(win.generate_engine_combo.currentData(), "ema")
        i18n.set_language("en")

    def test_settings_save_button_saves_and_shows_banner(self):
        win, saved = self._window({"ui_language": "tr"})
        win.show()
        win._switch_page(4, animate=False)
        win.btn_settings_save.click()
        self.assertTrue(saved)
        self.assertTrue(win.save_banner.isVisible())
        i18n.set_language("en")

    def test_on_generate_rejects_mismatched_active_engine(self):
        win, _ = self._window({"ui_language": "tr"})
        win.text_edit.setPlainText("Merhaba dünya")
        win._engine_name = "chatterbox"
        win.engine = SimpleNamespace(engine_name="ema", device_name="cpu")
        with patch.object(main_window.QMessageBox, "warning") as warn:
            result = win.on_generate()
        self.assertFalse(result)
        warn.assert_called_once()
        i18n.set_language("en")

    def test_close_event_notifies_when_minimizing_to_tray(self):
        from PyQt6.QtGui import QCloseEvent

        win, _ = self._window({"ui_language": "tr", "MINIMIZE_TO_TRAY": True})
        fake_tray = SimpleNamespace(isVisible=lambda: True, showMessage=lambda *a, **kw: calls.append(a))
        calls: list[tuple] = []
        win._tray_icon = fake_tray
        win._close_finalized = False
        event = QCloseEvent()
        win.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertEqual(len(calls), 1)
        self.assertIn("tepsi", calls[0][1].lower())
        i18n.set_language("en")

    def test_ahenk_removed_and_chatterbox_v3_registry_contract(self):
        from app import engines

        self.assertNotIn("ahenk_cep", engines.ENGINES)
        self.assertNotIn("ahenk_tts", engines.ENGINES)
        self.assertEqual(engines.spec("ahenk_cep").key, engines.DEFAULT_ENGINE)
        self.assertEqual(engines.spec("ahenk_tts").key, engines.DEFAULT_ENGINE)

        cb = engines.spec("chatterbox")
        self.assertIn("V3", cb.label)
        self.assertEqual(len(cb.languages), 23)

    def test_buttons_not_stretched_and_scan_button_present(self):
        from PyQt6.QtWidgets import QSizePolicy
        from app.widgets import ActionButton

        btn = ActionButton("Test")
        self.assertEqual(btn.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Maximum)
        icon_btn = ActionButton("", variant="icon")
        self.assertEqual(icon_btn.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed)

        win, _ = self._window({"ui_language": "tr"})
        self.assertTrue(hasattr(win, "btn_model_scan"))
        self.assertEqual(
            win.btn_compress_start.sizePolicy().horizontalPolicy(),
            QSizePolicy.Policy.Maximum,
        )
        self.assertEqual(
            win.btn_settings_save.sizePolicy().horizontalPolicy(),
            QSizePolicy.Policy.Maximum,
        )
        self.assertLessEqual(win.btn_compress_start.sizeHint().width(), 320)
        self.assertLessEqual(win.btn_settings_save.sizeHint().width(), 220)

    def test_qt_button_translator_localizes_standard_buttons(self):
        import i18n

        tr = main_window._VoxoraButtonTranslator()
        i18n.set_language("tr")
        self.assertEqual(tr.translate("QPlatformTheme", "OK"), "Tamam")
        self.assertEqual(tr.translate("QDialogButtonBox", "Yes"), "Evet")
        self.assertEqual(tr.translate("QDialogButtonBox", "No"), "Hayır")
        i18n.set_language("en")
        self.assertEqual(tr.translate("QPlatformTheme", "OK"), "OK")
        self.assertEqual(tr.translate("QDialogButtonBox", "Yes"), "Yes")
        self.assertEqual(tr.translate("QDialogButtonBox", "No"), "No")

    def test_auto_play_defaults_off_and_persists(self):
        win, saved = self._window({"ui_language": "tr"})
        self.assertFalse(win._auto_play_after_synth)
        self.assertFalse(win._auto_play_cb.isChecked())
        win._auto_play_cb.setChecked(True)
        self.assertTrue(win._auto_play_after_synth)
        self.assertTrue(saved)
        self.assertTrue(saved[-1]["auto_play_after_synth"])
        i18n.set_language("en")

    def test_auto_play_loads_saved_true_setting(self):
        win, _ = self._window({"ui_language": "tr", "auto_play_after_synth": True})
        self.assertTrue(win._auto_play_after_synth)
        self.assertTrue(win._auto_play_cb.isChecked())
        i18n.set_language("en")

    def test_synth_done_does_not_autoplay_when_disabled_or_in_queue(self):
        import tempfile
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            win, _ = self._window({"ui_language": "tr", "output_dir": tmp, "output_format": "wav"})
            wav = np.zeros(2400, dtype=np.float32)
            with patch.object(main_window.audio_player, "play_tensor") as play_mock:
                # Default OFF -> no autoplay
                win._on_synth_done(wav, 24000)
                play_mock.assert_not_called()

                # Enabled, but queue running -> still no autoplay
                win._auto_play_after_synth = True
                win._queue_running = True
                win._queue = ["birinci"]
                win._on_synth_done(wav, 24000)
                play_mock.assert_not_called()

                # Enabled and single production -> plays
                win._queue_running = False
                win._queue = []
                win._on_synth_done(wav, 24000)
                play_mock.assert_called_once()
        i18n.set_language("en")

    def test_queue_multi_item_reuses_dialog_and_retires_workers_safely(self):
        import tempfile
        import numpy as np
        from PyQt6.QtTest import QTest

        class FakeEngine:
            def synthesize(self, text, **kwargs):
                return np.full(1200, 0.05, dtype=np.float32), 24000

        with tempfile.TemporaryDirectory() as tmp:
            win, _ = self._window({
                "ui_language": "tr",
                "output_dir": tmp,
                "output_format": "wav",
                "auto_play_after_synth": True,
                "initial_model_scan_done": True,
            })
            win.engine = FakeEngine()
            win._engine_name = "ema"
            win._queue = [f"Sayfa metni {i}" for i in range(1, 6)]
            win.show()
            with patch.object(main_window.audio_player, "play_tensor") as play_mock:
                win.on_queue_run()
                first_dialog = win._synth_dialog
                self.assertIsNotNone(first_dialog)
                deadline = 0
                while (win._queue_running or win._synth_worker is not None or win._retiring_workers) and deadline < 200:
                    QTest.qWait(25)
                    deadline += 1
                self.assertFalse(win._queue_running)
                self.assertEqual(len(win._queue), 0)
                self.assertIsNone(win._synth_worker)
                self.assertEqual(len(win._retiring_workers), 0)
                self.assertIs(win._synth_dialog, first_dialog)
                self.assertEqual(win.production_count, 5)
                play_mock.assert_not_called()
                wav_files = list(main_window.Path(tmp).glob("*.wav"))
                self.assertEqual(len(wav_files), 5)
        i18n.set_language("en")

    def test_export_compressed_uses_no_window_flags_without_pydub(self):
        import os
        import subprocess
        import tempfile
        import numpy as np
        import audio_compressor

        ffmpeg = audio_compressor._ffmpeg_path()
        if not audio_compressor.ffmpeg_available():
            self.skipTest("ffmpeg gerekli")
        win, _ = self._window({"ui_language": "tr"})
        wav = np.sin(np.linspace(0, 200, 24000, dtype=np.float32)) * 0.2
        captured_flags: list[int] = []
        real_popen = subprocess.Popen

        def spy_popen(*args, **kwargs):
            captured_flags.append(int(kwargs.get("creationflags", 0)))
            return real_popen(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            out_opus = main_window.Path(tmp) / "test.opus"
            out_mp3 = main_window.Path(tmp) / "test.mp3"
            with patch.object(main_window.subprocess, "Popen", side_effect=spy_popen):
                win._export_compressed(wav, 24000, out_opus, "opus", "48k")
                win._export_compressed(wav, 24000, out_mp3, "mp3", "128k")
            self.assertTrue(out_opus.is_file() and out_opus.stat().st_size > 0)
            self.assertTrue(out_mp3.is_file() and out_mp3.stat().st_size > 0)
            if os.name == "nt":
                expected = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self.assertEqual(len(captured_flags), 2)
                self.assertTrue(all(f & expected for f in captured_flags))
        i18n.set_language("en")

    def test_stt_cards_are_stacked_vertically(self):
        win, _ = self._window({"ui_language": "tr"})
        grid = win._stt_models_grid
        self.assertGreater(grid.count(), 1)
        for i in range(grid.count()):
            row, col, _rs, _cs = grid.getItemPosition(i)
            self.assertEqual(col, 0, f"STT kart {i} col={col}, 0 olmalı (alt alta)")
        i18n.set_language("en")

    def test_reset_all_settings_resets_autoplay_tray_and_opus(self):
        win, _ = self._window({
            "ui_language": "tr",
            "auto_play_after_synth": True,
            "MINIMIZE_TO_TRAY": True,
            "output_format": "mp3",
        })
        with patch.object(main_window.QMessageBox, "question",
                          return_value=main_window.QMessageBox.StandardButton.Yes):
            win.on_reset_all_settings()
        self.assertFalse(win._auto_play_after_synth)
        self.assertFalse(win._auto_play_cb.isChecked())
        self.assertFalse(win._tray_option.is_enabled())
        self.assertFalse(win._tray_cb.isChecked())
        self.assertEqual(win._output_format, "opus")
        i18n.set_language("en")

    def test_second_model_download_queues_instead_of_error_popup(self):
        from PyQt6.QtTest import QTest

        class FakeWorker:
            def isRunning(self):
                return True

        win, _ = self._window({"ui_language": "tr"})
        win._model_worker = FakeWorker()
        win._active_model_download = ("stt", "balbal_v2")
        with patch.object(main_window.QMessageBox, "information") as info_mock:
            win._on_stt_model_install("parakeet_v2")
        info_mock.assert_not_called()
        self.assertEqual(win._model_download_queue, [("stt", "parakeet_v2")])
        self.assertEqual(win._stt_model_cards["parakeet_v2"]["status"].text(), "Kuyrukta")

        # Cancel removes from queue cleanly
        win._on_cancel_card_download("stt", "parakeet_v2")
        self.assertEqual(win._model_download_queue, [])

        # Queue starts automatically when active download finishes
        win._model_download_queue = [("stt", "parakeet_v2")]
        win._model_worker = None
        with patch.object(win, "_launch_stt_model_worker") as launch_mock:
            win._on_stt_model_installed("balbal_v2", "ok")
            QTest.qWait(30)
        launch_mock.assert_called_once_with("parakeet_v2")
        i18n.set_language("en")

    def test_model_worker_finished_preserves_queue_and_starts_next(self):
        """Worker 1 finishing must not wipe item 2 queued behind it."""
        from PyQt6.QtCore import QObject
        from PyQt6.QtTest import QTest

        win, _ = self._window({"ui_language": "tr"})
        worker = win._model_worker = QObject()
        win._active_model_download = ("stt", "balbal_v2")
        win._model_download_queue = [("stt", "parakeet_v2")]
        with patch.object(win, "sender", return_value=worker), \
             patch.object(win, "_launch_stt_model_worker") as launch_mock, \
             patch.object(win, "_on_background_worker_finished"):
            win._on_model_worker_finished()
            # Queue survives the finished handler untouched...
            self.assertEqual(win._model_download_queue, [("stt", "parakeet_v2")])
            self.assertIsNone(win._model_worker)
            self.assertIsNone(win._active_model_download)
            # ...and the queued item starts via the deferred timer path.
            QTest.qWait(30)
        launch_mock.assert_called_once_with("parakeet_v2")
        i18n.set_language("en")

    def test_model_worker_finished_ignores_stale_worker(self):
        """A finished signal from a non-active worker keeps the live one."""
        from PyQt6.QtCore import QObject

        win, _ = self._window({"ui_language": "tr"})
        live = win._model_worker = QObject()
        stale = QObject()
        win._active_model_download = ("tts", "ema")
        win._model_download_queue = [("stt", "parakeet_v2")]
        with patch.object(win, "sender", return_value=stale), \
             patch.object(win, "_on_background_worker_finished"):
            win._on_model_worker_finished()
        self.assertIs(win._model_worker, live)
        self.assertEqual(win._active_model_download, ("tts", "ema"))
        self.assertEqual(win._model_download_queue, [("stt", "parakeet_v2")])
        i18n.set_language("en")

    def test_cancel_card_download_only_cancels_matching_active_item(self):
        win, _ = self._window({"ui_language": "tr"})
        with patch.object(win, "on_cancel_model_install") as cancel_mock:
            # Active is None: clicking an unrelated card must not cancel.
            win._active_model_download = None
            win._model_download_queue = []
            win._on_cancel_card_download("stt", "parakeet_v2")
            cancel_mock.assert_not_called()
            # Active mismatched: unrelated card must not cancel it either.
            win._active_model_download = ("stt", "balbal_v2")
            win._on_cancel_card_download("stt", "parakeet_v2")
            cancel_mock.assert_not_called()
            win._on_cancel_card_download("tts", "balbal_v2")
            cancel_mock.assert_not_called()
            # Matching active item: cancel fires exactly once.
            win._on_cancel_card_download("stt", "balbal_v2")
            cancel_mock.assert_called_once_with()
        i18n.set_language("en")

    def test_save_settings_preserves_custom_model_paths(self):
        saved_store = {
            "ui_language": "tr",
            "custom_model_paths": {"stt": {"whisper_turbo": "D:/Models/whisper"}},
        }
        win, saved = self._window(dict(saved_store))
        # Simulate in-memory settings being stale (missing custom_model_paths) while disk has it
        win.settings = {"ui_language": "tr"}
        with patch.object(main_window, "load_settings", return_value=dict(saved_store)):
            win._save_current_settings()
            self.assertEqual(
                saved[-1].get("custom_model_paths"),
                saved_store["custom_model_paths"],
            )
            win._settings_saved_on_close = False
            win._save_before_close()
            self.assertEqual(
                saved[-1].get("custom_model_paths"),
                saved_store["custom_model_paths"],
            )
        i18n.set_language("en")

    def test_initial_model_scan_auto_links_and_marks_done(self):
        from pathlib import Path
        from app.model_scanner import DiscoveredModel

        win, saved = self._window({"ui_language": "tr"})
        fake_entry = DiscoveredModel(
            category="stt",
            engine_key="whisper_turbo",
            label="Whisper large-v3-turbo",
            path=Path("D:/Models/whisper"),
            size_bytes=1024,
            already_linked=False,
        )
        with patch("app.model_manager.is_linked", return_value=False), \
             patch("app.model_manager.stt_state_for", return_value=SimpleNamespace(installed=False)), \
             patch("app.model_manager.link_local_model") as link_mock, \
             patch.object(win, "_refresh_models_page"), \
             patch.object(win, "_populate_stt_engine_combo"):
            win._on_initial_model_scan_done([fake_entry])
        link_mock.assert_called_once_with("stt", "whisper_turbo", fake_entry.path)
        self.assertTrue(saved[-1].get("initial_model_scan_done"))
        i18n.set_language("en")

    def test_init_engine_async_closes_old_dialog_and_retires_running_loader(self):
        from PyQt6.QtCore import QObject, pyqtSignal

        class FakeLoader(QObject):
            status = pyqtSignal(str)
            ok = pyqtSignal(object)
            fail = pyqtSignal(str)
            finished = pyqtSignal()

            def __init__(self, engine_name=None):
                super().__init__()
                self.engine_name = engine_name
                self.running = False

            def isRunning(self):
                return self.running

            def start(self):
                self.running = True

        class FakeDialog:
            def __init__(self, _parent=None):
                self.closed = False
                self.deleted = False

            def add_status(self, _msg):
                pass

            def show(self):
                pass

            def close(self):
                self.closed = True

            def deleteLater(self):
                self.deleted = True

        real_init = MainWindow._init_engine_async
        win, _ = self._window({"ui_language": "tr"})
        win._first_run_pending = False
        created_loaders: list[FakeLoader] = []
        created_dialogs: list[FakeDialog] = []

        def make_loader(engine_name=None):
            loader = FakeLoader(engine_name)
            created_loaders.append(loader)
            return loader

        def make_dialog(parent=None):
            dlg = FakeDialog(parent)
            created_dialogs.append(dlg)
            return dlg

        with patch.object(main_window, "EngineLoader", side_effect=make_loader), \
             patch.object(main_window, "ModelLoadDialog", side_effect=make_dialog):
            real_init(win)
            self.assertEqual(len(created_dialogs), 1)
            self.assertEqual(len(created_loaders), 1)
            real_init(win)

        self.assertEqual(len(created_dialogs), 2)
        self.assertTrue(created_dialogs[0].closed)
        self.assertTrue(created_dialogs[0].deleted)
        self.assertIn(created_loaders[0], win._retired_loaders)
        self.assertIs(win._loader, created_loaders[1])
        # Finishing retired loader removes it cleanly
        created_loaders[0].running = False
        created_loaders[0].finished.emit()
        self.assertNotIn(created_loaders[0], win._retired_loaders)
        i18n.set_language("en")

    def test_first_run_suppresses_competing_dialog_and_duplicate_ema_loader(self):
        from PyQt6.QtCore import QObject, pyqtSignal

        class FakeLoader(QObject):
            status = pyqtSignal(str)
            ok = pyqtSignal(object)
            fail = pyqtSignal(str)
            finished = pyqtSignal()

            def __init__(self, engine_name=None):
                super().__init__()
                self.engine_name = engine_name

            def isRunning(self):
                return True

            def start(self):
                pass

        real_init = MainWindow._init_engine_async
        win, _ = self._window({"ui_language": "tr"})
        win._first_run_pending = True
        win._engine_name = "ema"

        with patch.object(main_window, "EngineLoader", side_effect=FakeLoader), \
             patch.object(main_window, "ModelLoadDialog") as dialog_cls:
            real_init(win)
        dialog_cls.assert_not_called()
        self.assertIsNone(win._model_dialog)
        self.assertTrue(win._engine_loading)

        # Choosing EMA while it is already loading must not spawn a second loader
        with patch.object(win, "_init_engine_async") as init_mock:
            win._on_first_run_selected("ema")
        self.assertFalse(win._first_run_pending)
        init_mock.assert_not_called()

        # Choosing EMA once already loaded also must not reload
        win._engine_loading = False
        win.engine = SimpleNamespace(engine_name="ema", device_name="cpu")
        with patch.object(win, "_init_engine_async") as init_mock:
            win._on_first_run_selected("ema")
        init_mock.assert_not_called()
        i18n.set_language("en")


if __name__ == "__main__":
    unittest.main()
