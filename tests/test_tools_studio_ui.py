"""UI contract tests for Maket A Tools Studio and FileDropZone."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from app import main_window  # noqa: E402
from app.widgets import FileDropZone  # noqa: E402


class ToolsStudioUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, settings: dict | None = None):
        stored = dict(settings or {"ui_language": "tr"})
        with patch.object(main_window, "load_settings", return_value=stored), \
             patch.object(main_window, "load_history", return_value=[]), \
             patch.object(main_window, "save_settings", side_effect=lambda d: stored.update(d)), \
             patch.object(main_window.MainWindow, "_init_engine_async"), \
             patch.object(main_window.MainWindow, "_build_tray"):
            win = main_window.MainWindow()
        self.addCleanup(win.close)
        self.addCleanup(i18n.set_language, "en")
        return win

    def test_all_eight_tools_present_and_sysinfo_in_settings(self):
        win = self._window({"ui_language": "tr"})
        self.assertEqual(len(win._tool_buttons), 8)
        self.assertEqual(win._tool_stack.count(), 8)

        win._switch_page(2, animate=False)
        for idx in range(8):
            win._switch_tool(idx)
            self.assertEqual(win._tool_stack.currentIndex(), idx)
            self.assertFalse(win.btn_compress_start.isHidden())

        win._switch_tool(1)
        self.assertEqual(win.btn_compress_start.text(), "Sesi Çıkar")
        win._switch_tool(0)
        self.assertEqual(win.btn_compress_start.text(), "Sıkıştırmayı Başlat")

        # Reset merged into Updates tab (index 4); Sistem Bilgisi at index 5 with inline details
        self.assertEqual(len(win._settings_cat_buttons), 6)
        self.assertEqual(win._settings_stack.count(), 6)
        win._switch_page(4, animate=False)
        win._switch_settings_cat(4)
        self.assertEqual(win._settings_stack.currentIndex(), 4)
        self.assertTrue(win._settings_stack.widget(4).isAncestorOf(win.btn_reset_settings))
        win._switch_settings_cat(5)
        self.assertEqual(win._settings_stack.currentIndex(), 5)
        self.assertTrue(win._settings_stack.widget(5).isAncestorOf(win.gpu_label))
        self.assertTrue(win._settings_stack.widget(5).isAncestorOf(win._sys_engines_label))
        self.assertFalse(hasattr(win, "btn_system_info"))

    def test_ui_chime_sounds_valid_wav_and_safe_offscreen(self):
        from app import ui_sounds

        for kind in ("save", "tray"):
            data = ui_sounds._build_chime_wav(kind)
            self.assertTrue(data.startswith(b"RIFF"))
            self.assertIn(b"WAVE", data[:16])
            self.assertGreater(len(data), 1000)
        # QT_QPA_PLATFORM is "offscreen" in tests, so play_ui_sound must skip cleanly
        self.assertFalse(ui_sounds.play_ui_sound("save"))
        self.assertFalse(ui_sounds.play_ui_sound("tray"))

    def test_send_to_stt_switches_to_stt_studio(self):
        win = self._window({"ui_language": "tr"})
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            temp_audio = Path(tf.name)
        try:
            win._tools_studio.send_to_stt_requested.emit(str(temp_audio))
            self.assertEqual(win._stt_audio_path, str(temp_audio))
            self.assertEqual(win.pages.currentIndex(), 0)
            self.assertEqual(win._prod_stack.currentIndex(), 1)
            self.assertEqual(win.stt_file_label.text(), temp_audio.name)
        finally:
            temp_audio.unlink(missing_ok=True)

    def test_live_retranslate_updates_tools_studio(self):
        win = self._window({"ui_language": "tr"})
        i18n.set_language("en")
        win._refresh_dynamic_texts()
        win._switch_tool(1)
        self.assertEqual(win.btn_compress_start.text(), "Extract Audio")
        i18n.set_language("tr")
        win._refresh_dynamic_texts()
        self.assertEqual(win.btn_compress_start.text(), "Sesi Çıkar")

    def test_file_drop_zone_filters_extensions(self):
        zone = FileDropZone("Drop", "Hint", "Browse", extensions=(".mp4", ".mkv"))
        from PyQt6.QtCore import QMimeData, QUrl
        mime = QMimeData()
        mime.setUrls([
            QUrl.fromLocalFile(r"C:\tmp\video.mp4"),
            QUrl.fromLocalFile(r"C:\tmp\notes.txt"),
            QUrl.fromLocalFile(r"C:\tmp\movie.mkv"),
        ])
        matched = zone._matching_paths(mime)
        self.assertEqual(len(matched), 2)
        self.assertTrue(all(p.endswith((".mp4", ".mkv")) for p in matched))


if __name__ == "__main__":
    unittest.main()
