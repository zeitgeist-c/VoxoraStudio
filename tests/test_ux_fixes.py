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


if __name__ == "__main__":
    unittest.main()
